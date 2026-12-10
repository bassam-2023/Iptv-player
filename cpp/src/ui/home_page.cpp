#include "ui/home_page.h"

#include "ui/ambient.h"

#include "appclock.h"
#include "expiry.h"
#include "ui/home_page_p.h"

#include "perf_trace.h"
#include "ui/epg_guide.h"
#include "ui/icons.h"
#include "ui/menus.h"
#include "ui/motion.h"
#include "ui/poster_art.h"
#include "ui/textfmt.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QApplication>
#include <QButtonGroup>
#include <QCoreApplication>
#include <QDateTime>
#include <QEnterEvent>
#include <QEvent>
#include <QFrame>
#include <QGraphicsOpacityEffect>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QLinearGradient>
#include <QLocale>
#include <QMenu>
#include <QMouseEvent>
#include <QOpenGLWidget>
#include <QPainter>
#include <QPainterPath>
#include <QPen>
#include <QPixmapCache>
#include <QProgressBar>
#include <QRadialGradient>
#include <QRegularExpression>
#include <QScrollBar>
#include <QStyle>
#include <QStackedWidget>
#include <QTimer>
#include <QVBoxLayout>
#include <QWheelEvent>

#include <algorithm>
#include <cmath>

namespace {

constexpr int SIDEBAR_W = 232;
constexpr int SIDEBAR_W_COLLAPSED = 62;
constexpr int BRAND_ROOM_W = 172;  // the sidebar width at which logo, wordmark and expand button fit
constexpr int CARD_W = 288;        // a channel tile's picture, 16:9
constexpr int CARD_H = 162;
constexpr int TILE_H = CARD_H + 12 + 22;  // the picture, the gap and the caption line (BackdropTile)
constexpr int TILE_RADIUS = 10;
constexpr int TILE_GAP = 20;       // between tiles on a shelf
constexpr int SEARCH_GROUP_CAP = 12;  // rows per group in the "All" search view
constexpr int SEARCH_FULL_CAP = 150;  // rows when a single group is filtered
constexpr int SEARCH_DEBOUNCE_MS = 200;
// The chip label and the result kind: "all" first, the rest double as the group order.
const QList<std::pair<QString, QString>> &searchFilters()
{
    static const QList<std::pair<QString, QString>> filters = {
        {QStringLiteral("All"), QStringLiteral("all")},
        {QStringLiteral("Channels"), QStringLiteral("channel")},
        {QStringLiteral("Categories"), QStringLiteral("category")},
        {QStringLiteral("Playlists"), QStringLiteral("playlist")},
    };
    return filters;
}
constexpr int FAV_GAP = 20;      // the Favorites grid's gutter, across
constexpr int FAV_ROW_GAP = 28;  // ... and down
constexpr int ROW_PAD_Y = 2;  // the strip's top and bottom margin inside a shelf
constexpr int PIXMAP_CACHE_MIN_KB = 32 * 1024;  // the same floor poster_art sets (DESIGN.md)

enum Page { PAGE_DASH, PAGE_LIVE, PAGE_FAV, PAGE_SEARCH, PAGE_SETTINGS, PAGE_GUIDE };

bool isActivateKey(const QKeyEvent *event)
{
    const int key = event->key();
    return key == Qt::Key_Return || key == Qt::Key_Enter || key == Qt::Key_Space;
}

// Re-evaluates QSS after a dynamic-property change. Descendant rules keyed on an ancestor's property never refresh on their own, so
// callers pass the affected children too.
void repolish(std::initializer_list<QWidget *> widgets)
{
    for (QWidget *w : widgets) {
        w->style()->unpolish(w);
        w->style()->polish(w);
        w->update();
    }
}

void repolishAll(const QList<QWidget *> &widgets)
{
    for (QWidget *w : widgets) {
        w->style()->unpolish(w);
        w->style()->polish(w);
        w->update();
    }
}

QColor tinted(const QString &token, int alpha)
{
    QColor c(token);
    c.setAlpha(alpha);
    return c;
}

// Python's text[:limit - 1] + "…", counting code points as Python's len does.
QString elide(const QString &text, int limit)
{
    const QList<uint> points = text.toUcs4();
    if (points.size() <= limit)
        return text;
    return QString::fromUcs4(reinterpret_cast<const char32_t *>(points.constData()), limit - 1) + QStringLiteral("…");
}

QString commas(qint64 n)
{
    return QLocale(QLocale::English).toString(n);
}

// Composed tile and hero art lives in QPixmapCache: its limit must be at least the app-wide floor.
void ensurePixmapCache()
{
    if (QPixmapCache::cacheLimit() < PIXMAP_CACHE_MIN_KB)
        QPixmapCache::setCacheLimit(PIXMAP_CACHE_MIN_KB);
}

// Scrolls every enclosing QScrollArea so a keyboard-focused widget is on screen: carousels scroll horizontally, pages vertically.
void ensureVisible(QWidget *widget)
{
    for (QWidget *parent = widget->parentWidget(); parent; parent = parent->parentWidget()) {
        if (auto *scroll = qobject_cast<QScrollArea *>(parent)) {
            // A shelf keeps the card clear of its 40px right-edge fade.
            const int xm = scroll->objectName() == QLatin1String("RowScroll") ? 48 : 16;
            scroll->ensureWidgetVisible(widget, xm, 16);
        }
    }
}

QString hostLabel(const QString &host)
{
    QString label = host.split(QStringLiteral("://")).constLast();
    while (label.startsWith(QLatin1Char('/')))
        label.remove(0, 1);
    while (label.endsWith(QLatin1Char('/')))
        label.chop(1);
    return label.isEmpty() ? QStringLiteral("Playlist") : label;
}

// The quality word a tile and the hero show: the provider's own tier, 4K, FHD or HD, else nothing.
QString tileQuality(const QString &name)
{
    const QString upper = name.toUpper();
    if (upper.contains(QLatin1String("4K")) || upper.contains(QLatin1String("UHD")))
        return QStringLiteral("4K");
    if (upper.contains(QLatin1String("FHD")))
        return QStringLiteral("FHD");
    if (upper.contains(QLatin1String("HD")))
        return QStringLiteral("HD");
    return {};
}

// A favourite's or a list channel's meta line: its number.
QString numberMeta(const Stream &item)
{
    return item.num ? QString::number(*item.num) : QString();
}

// Everything a carousel tile shows of item except the per-visit "when" line: an equal ident is an identical tile, so a Home revisit can
// keep it instead of rebuilding.
QString itemIdent(const Stream &item)
{
    return QString::number(item.id) + QChar(0x1f) + item.name + QChar(0x1f) + item.icon;
}

// "From {category}" for the list-sample shelf: the Live TV list label without its trailing " (N)" count.
QString fromLabel(const QString &category)
{
    static const QRegularExpression countSuffix(QStringLiteral("\\s*\\(\\s*[\\d,.]+\\s*\\)\\s*$"), QRegularExpression::UseUnicodePropertiesOption);
    const QString name = textfmt::cleanName(category).remove(countSuffix).trimmed();
    if (name.isEmpty())
        return QStringLiteral("More channels");
    return name.toLower().startsWith(QLatin1String("from ")) ? name : QStringLiteral("From ") + name;
}

QString hhmm(qint64 ts)
{
    return QDateTime::fromSecsSinceEpoch(ts).toString(QStringLiteral("HH:mm"));
}

// "A / M" when the active count is known, "M max" when only the limit is, nothing when neither: never a literal "?".
std::optional<QString> formatConnections(const QString &active, const QString &cap)
{
    const auto known = [](const QString &v) {
        const QString t = v.trimmed();
        return !t.isEmpty() && t != QLatin1String("?") && t != QLatin1String("None");
    };
    if (known(active) && known(cap))
        return QStringLiteral("%1 / %2").arg(active, cap);
    if (known(cap))
        return QStringLiteral("%1 max").arg(cap);
    if (known(active))
        return QStringLiteral("%1 active").arg(active);
    return std::nullopt;
}

// Parks focus on the non-focusable container host before widgets under it are deleted: deleting a focused card makes Qt hand focus to
// the "next" one with TabFocusReason, which cascades through every rebuilt card and scrolls each into view. doomed: only park when the
// focus is inside one of these, as a partial rebuild keeps the others.
template <typename T>
void parkFocus(QWidget *host, const QList<T *> *doomed = nullptr)
{
    QWidget *fw = QApplication::focusWidget();
    if (!host || !fw || !host->isAncestorOf(fw))
        return;
    if (doomed && std::none_of(doomed->begin(), doomed->end(), [fw](T *w) { return fw == w || w->isAncestorOf(fw); }))
        return;
    host->setFocus(Qt::OtherFocusReason);
}

void clearLayout(QLayout *layout)
{
    parkFocus<QWidget>(layout->parentWidget());
    while (layout->count()) {
        QLayoutItem *item = layout->takeAt(0);
        if (QWidget *widget = item->widget()) {
            // Reparented now, so the old widget stops rendering at once: deleteLater alone leaves it visible until the event loop runs,
            // which ghosts when a grid is rebuilt twice in a row.
            widget->setParent(nullptr);
            widget->deleteLater();
        } else if (QLayout *child = item->layout()) {
            clearLayout(child);
        }
        delete item;
    }
}

// A vertical page scroller (#DashScroll): frameless, resizable content, eased mouse-wheel notches and not a Tab stop of its own. A focused
// scroll area draws nothing, so Tab seemed to do nothing; its cards still scroll into view when they take focus.
template <typename Scroll>
Scroll *pageScroll(Scroll *scroll)
{
    scroll->setObjectName(QStringLiteral("DashScroll"));
    scroll->setWidgetResizable(true);
    scroll->setFrameShape(QFrame::NoFrame);
    scroll->setFocusPolicy(Qt::NoFocus);
    scroll->setVerticalScrollBar(new SolidScrollBar(theme::APP_BG, scroll));
    motion::installSmoothScroll(scroll);
    return scroll;
}

// A carousel shelf: no scrollbar, hover paddles and a right-edge fade, eased tilt and Shift-wheel scrolling, and never a Tab stop of its
// own (its cards are). paddleY centres the paddles on the cards.
std::pair<QScrollArea *, QHBoxLayout *> hScroller(int height = TILE_H + 2 * ROW_PAD_Y + 4, std::optional<int> paddleY = std::nullopt, int spacing = TILE_GAP)
{
    auto *scroll = new home::HScroll;
    scroll->setObjectName(QStringLiteral("RowScroll"));
    scroll->setFocusPolicy(Qt::NoFocus);
    scroll->setWidgetResizable(true);
    scroll->setFrameShape(QFrame::NoFrame);
    scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    scroll->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    scroll->setFixedHeight(height);
    // Transparent, not a SolidContent: the page's glow shows through, so a sideways scroll repaints the strip instead of moving pixels
    // that would drag the glow along with the cards.
    auto *inner = new QWidget;
    inner->setObjectName(QStringLiteral("RowInner"));
    auto *strip = new QHBoxLayout(inner);
    strip->setContentsMargins(0, ROW_PAD_Y, 0, ROW_PAD_Y);
    strip->setSpacing(spacing);
    scroll->setWidget(inner);
    inner->setAutoFillBackground(false);  // setWidget turns it on, and the palette's window colour would cover the glow
    // The design's paddle: 28 px in from the shelf's right edge, on the pictures' middle.
    RowPaddles *paddles = attachRowPaddles(scroll, std::nullopt, true, true, 28 - ambient::FaceButton::RING);
    if (paddleY)
        paddles->setCenterY(paddleY);
    motion::installSmoothScroll(scroll, Qt::Horizontal, 260, CARD_W / 2);
    return {scroll, strip};
}

// A small accent "See all" / "Show all" text link (#SeeAll), with hover, pressed and focus chrome from QSS.
// A section header with its content: tight header-to-row spacing (10px) inside, while the dashboard spaces whole sections further apart,
// so each title visibly belongs to the row under it.
QWidget *sectionBlock(QWidget *header, std::initializer_list<QWidget *> widgets)
{
    auto *box = new QWidget;
    auto *lay = new QVBoxLayout(box);
    lay->setContentsMargins(0, 0, 0, 0);
    lay->setSpacing(10);
    lay->addWidget(header);
    for (QWidget *w : widgets)
        lay->addWidget(w);
    return box;
}

// A page heading, the design's 72 px display title, with an optional subtitle, which subOut receives so the caller can update it.
QWidget *pageHeader(const QString &title, const std::optional<QString> &subtitle = std::nullopt, QLabel **subOut = nullptr)
{
    auto *box = new QWidget;
    auto *lay = new QVBoxLayout(box);
    lay->setContentsMargins(0, 0, 0, 0);
    lay->setSpacing(0);
    auto *t = new home::FitTitle(44, 72, 700, 78, -0.025, 66.0 / 72.0);
    t->setObjectName(QStringLiteral("PageTitle"));
    t->setText(title);
    lay->addWidget(t);
    if ((subtitle && !subtitle->isEmpty()) || subOut) {
        lay->addSpacing(std::max(0, 10 - t->overhang()));
        auto *sub = new QLabel(subtitle.value_or(QString()));
        sub->setObjectName(QStringLiteral("PageSubtitle"));
        sub->setFont(theme::font(15, 400, 100, true));
        lay->addWidget(sub);
        if (subOut)
            *subOut = sub;
    }
    return box;
}

// A Settings hairline: across a section's top or a row's bottom, stopping RING px short of the right edge, where the faces' halo
// room is (the page's right margin is that much narrower).
class RuledBox : public QFrame {
public:
    RuledBox(bool top, int alpha, int inset = ambient::FaceButton::RING) : m_top(top), m_alpha(alpha), m_inset(inset) {}

protected:
    void paintEvent(QPaintEvent *event) override
    {
        QFrame::paintEvent(event);
        QPainter p(this);
        p.fillRect(QRect(0, m_top ? 0 : height() - 1, width() - m_inset, 1), QColor(255, 255, 255, m_alpha));
    }

private:
    bool m_top;
    int m_alpha;
    int m_inset;
};

// A Settings section, the design's two-column grid: a 220 px heading, 40 px, then its content, 36 px above and below, under a hairline.
QWidget *settingsSection(const QString &title, QWidget *content)
{
    auto *sec = new RuledBox(true, 20);
    sec->setObjectName(QStringLiteral("SettingsSection"));
    auto *lay = new QHBoxLayout(sec);
    lay->setContentsMargins(0, 36, 0, 36);
    lay->setSpacing(40);
    auto *h = new QLabel(title);
    h->setObjectName(QStringLiteral("SettingsSectionTitle"));
    QFont f = theme::font(30, 700, 80);
    f.setLetterSpacing(QFont::AbsoluteSpacing, -0.3);
    h->setFont(f);
    h->setFixedWidth(220);
    h->setAlignment(Qt::AlignLeft | Qt::AlignTop);
    h->setContentsMargins(0, 7, 0, 0);
    lay->addWidget(h, 0, Qt::AlignTop);
    lay->addWidget(content, 1);
    return sec;
}

// A Settings row, the design's srow(): a 17 px title and a 14 px hint on the left, the control on the right, at least 76 px tall, over a
// hairline. inset: the control's distance from the right edge; a face keeps its own RING px there, anything else needs it added.
QFrame *settingsRow(const QString &title, const QString &hint, QWidget *control, int inset = ambient::FaceButton::RING)
{
    auto *row = new RuledBox(false, 18);
    row->setObjectName(QStringLiteral("SettingsRow"));
    row->setMinimumHeight(77);  // 76 and the hairline
    auto *lay = new QHBoxLayout(row);
    lay->setContentsMargins(0, 10, inset, 11);
    lay->setSpacing(24);
    auto *col = new QVBoxLayout;
    col->setSpacing(3);
    col->addStretch(1);
    auto *t = new QLabel(title);
    t->setObjectName(QStringLiteral("SettingsRowLabel"));
    t->setFont(theme::font(17, 600));
    col->addWidget(t);
    if (!hint.isEmpty()) {
        auto *h = new QLabel(hint);
        h->setObjectName(QStringLiteral("SettingsRowHint"));
        h->setFont(theme::font(14, 400));
        h->setWordWrap(true);
        col->addWidget(h);
    }
    col->addStretch(1);
    lay->addLayout(col, 1);
    lay->addWidget(control, 0, Qt::AlignVCenter);
    return row;
}

// "Expires 17 Mar 2030" or "Connections 0 / 1": two labels, so the value can be read on its own, in one 15 px tabular face. tone "warn"
// or "bad" colours the value.
QWidget *metaPair(const QString &label, const QString &value, const QString &tone = {})
{
    auto *host = new QWidget;
    auto *row = new QHBoxLayout(host);
    row->setContentsMargins(0, 0, 0, 0);
    row->setSpacing(4);
    auto *lbl = new QLabel(label);
    lbl->setObjectName(QStringLiteral("AccountMetaLabel"));
    lbl->setFont(theme::font(15, 400, 100, true));
    auto *val = new QLabel(value);
    val->setObjectName(QStringLiteral("AccountMetaValue"));
    val->setFont(theme::font(15, 400, 100, true));
    if (!tone.isEmpty())
        val->setProperty("tone", tone);
    row->addWidget(lbl);
    row->addWidget(val);
    return host;
}

// The account's meta line: its pairs side by side, 28 px apart, and one that doesn't fit on the next line, 4 px down (the design's
// flex-wrap), so a long date never gets cut.
class MetaFlow : public QWidget {
public:
    MetaFlow()
    {
        QSizePolicy sp(QSizePolicy::Preferred, QSizePolicy::Preferred);
        sp.setHeightForWidth(true);
        setSizePolicy(sp);
    }
    void clear()
    {
        qDeleteAll(m_items);
        m_items.clear();
        updateGeometry();
    }
    void add(QWidget *w)
    {
        w->setParent(this);
        m_items.append(w);
        w->show();
        place(width(), true);
        updateGeometry();
    }
    bool hasHeightForWidth() const override { return true; }
    int heightForWidth(int width) const override { return place(width, false); }
    QSize sizeHint() const override
    {
        int w = 0;
        int h = 0;
        for (const QWidget *item : m_items) {
            w += (w ? 28 : 0) + item->sizeHint().width();
            h = std::max(h, item->sizeHint().height());
        }
        return {w, h};
    }
    QSize minimumSizeHint() const override
    {
        int w = 0;
        for (const QWidget *item : m_items)
            w = std::max(w, item->sizeHint().width());
        return {w, 0};
    }

protected:
    void resizeEvent(QResizeEvent *event) override
    {
        QWidget::resizeEvent(event);
        place(width(), true);
    }

private:
    int place(int width, bool move) const
    {
        int x = 0;
        int y = 0;
        int lineH = 0;
        for (QWidget *item : m_items) {
            const QSize hint = item->sizeHint();
            if (x > 0 && x + hint.width() > width) {
                x = 0;
                y += lineH + 4;
                lineH = 0;
            }
            if (move)
                item->setGeometry(x, y, std::min(hint.width(), std::max(0, width)), hint.height());
            x += hint.width() + 28;
            lineH = std::max(lineH, hint.height());
        }
        return y + lineH;
    }

    QList<QWidget *> m_items;
};

// An accent preset's swatch: a 32 px disc, ringed in white 3 px out when it's the one in use. RING px around it hold the ring.
class AccentSwatch : public QAbstractButton {
public:
    AccentSwatch(const QString &color, QWidget *parent = nullptr) : QAbstractButton(parent), m_color(color)
    {
        setCheckable(true);
        setFixedSize(42, 42);
        setCursor(Qt::PointingHandCursor);
        setFocusPolicy(Qt::TabFocus);
        setAttribute(Qt::WA_Hover, true);
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        const QRectF disc(5, 5, 32, 32);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(m_color));
        p.drawEllipse(isDown() ? disc.adjusted(1, 1, -1, -1) : disc);
        QColor ring;
        if (isChecked() || theme::focusVisible(this))
            ring = QColor(theme::FACE);
        else if (underMouse())
            ring = QColor(255, 255, 255, 90);
        if (ring.isValid()) {
            p.setPen(QPen(ring, 2));
            p.setBrush(Qt::NoBrush);
            p.drawEllipse(disc.adjusted(-4, -4, 4, 4));
        }
    }
    void enterEvent(QEnterEvent *event) override
    {
        QAbstractButton::enterEvent(event);
        update();
    }
    void leaveEvent(QEvent *event) override
    {
        QAbstractButton::leaveEvent(event);
        update();
    }

private:
    QString m_color;
};

// A Settings > App entry, the design's rw(): a white 40 px disc with the room's icon, the label, a chevron flush right; 64 px tall, over
// a hairline, lit faintly on hover.
class SettingsAction : public QAbstractButton {
public:
    SettingsAction(const QString &iconKind, const QString &label, QWidget *parent = nullptr) : QAbstractButton(parent), m_kind(iconKind)
    {
        setText(label);
        setObjectName(QStringLiteral("SettingsAction"));
        setFixedHeight(64);
        setCursor(Qt::PointingHandCursor);
        setFocusPolicy(Qt::TabFocus);
        setAttribute(Qt::WA_Hover, true);
        setAccessibleName(label);
        connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
    }
    QSize sizeHint() const override { return {360, 64}; }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setRenderHint(QPainter::TextAntialiasing, true);
        const QRectF box = QRectF(rect());
        p.setPen(Qt::NoPen);
        if ((underMouse() || isDown()) && isEnabled()) {
            p.setBrush(QColor(255, 255, 255, isDown() ? 18 : 10));
            p.drawRoundedRect(box, 14, 14);
        }
        p.fillRect(QRectF(6, box.height() - 1, box.width() - 12, 1), QColor(255, 255, 255, 18));
        const QRectF disc(8, (box.height() - 40) / 2.0, 40, 40);
        p.setBrush(QColor(theme::FACE));
        p.drawEllipse(disc);
        const qreal dpr = devicePixelRatioF();
        p.drawPixmap(QPointF(disc.left() + 10, disc.top() + 10), ambient::icon(m_kind, 20, dpr));
        p.setPen(QColor(theme::TEXT_HI));
        p.setFont(theme::font(17, 600));
        const QRectF textBox(disc.right() + 16, 0, box.width() - disc.right() - 16 - 8 - 18 - 12, box.height());
        p.drawText(textBox, Qt::AlignLeft | Qt::AlignVCenter, text());
        p.drawPixmap(QPointF(box.width() - 8 - 18, (box.height() - 18) / 2.0), ambient::icon(QStringLiteral("chevron"), 18, dpr, QColor(0x8C, 0x90, 0x99)));
        if (theme::focusVisible(this)) {
            p.setPen(QPen(QColor(theme::FACE), 2));
            p.setBrush(Qt::NoBrush);
            p.drawRoundedRect(box.adjusted(1, 1, -1, -1), 13, 13);
        }
    }
    void keyPressEvent(QKeyEvent *event) override
    {
        if (isActivateKey(event) && !event->isAutoRepeat()) {
            event->accept();
            click();
            return;
        }
        QAbstractButton::keyPressEvent(event);
    }
    void enterEvent(QEnterEvent *event) override
    {
        QAbstractButton::enterEvent(event);
        update();
    }
    void leaveEvent(QEvent *event) override
    {
        QAbstractButton::leaveEvent(event);
        update();
    }

private:
    QString m_kind;
};

QString searchMeta(const home::SearchHit &hit)
{
    if (hit.kind == QLatin1String("channel"))
        return textfmt::cleanName(hit.stream.category.isEmpty() ? QStringLiteral("Live") : hit.stream.category);
    if (hit.kind == QLatin1String("category"))
        return QStringLiteral("Category");
    if (hit.kind == QLatin1String("playlist"))
        return hostLabel(hit.profile.host);
    return {};
}

// "Live" with its red dot, after a channel result's name.
class LiveBadge : public QWidget {
public:
    LiveBadge()
    {
        setObjectName(QStringLiteral("SearchLive"));
        const QFontMetrics fm(font());
        setFixedSize(12 + fm.horizontalAdvance(QStringLiteral("Live")), fm.height());
    }

    QFont font() const { return theme::font(12.5, 700); }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(theme::LIVE));
        p.drawEllipse(QRectF(0, height() / 2.0 - 3, 6, 6));
        p.setFont(font());
        p.setPen(QColor(0xFF, 0x6B, 0x7C));
        p.drawText(QRectF(12, 0, width() - 12, height()), Qt::AlignVCenter | Qt::AlignLeft, QStringLiteral("Live"));
    }
};

// The search field's round clear key: a faint dark disc on the white pill, the cross in the room's colours.
class SearchClearKey : public QAbstractButton {
public:
    SearchClearKey()
    {
        setObjectName(QStringLiteral("SearchClear"));
        setFixedSize(52, 52);
        setCursor(Qt::PointingHandCursor);
        setFocusPolicy(Qt::TabFocus);
        setToolTip(QStringLiteral("Clear search"));
        setAttribute(Qt::WA_Hover, true);
        connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setRenderHint(QPainter::SmoothPixmapTransform, true);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(0, 0, 0, isDown() ? 36 : underMouse() ? 26 : 15));
        p.drawEllipse(QRectF(rect()));
        if (theme::focusVisible(this)) {
            p.setPen(QPen(QColor(theme::INK), 2));
            p.setBrush(Qt::NoBrush);
            p.drawEllipse(QRectF(rect()).adjusted(1, 1, -1, -1));
        }
        p.drawPixmap(QPointF((width() - 22) / 2.0, (height() - 22) / 2.0), ambient::icon(QStringLiteral("close"), 22, devicePixelRatioF()));
    }
    void enterEvent(QEnterEvent *event) override
    {
        update();
        QAbstractButton::enterEvent(event);
    }
    void leaveEvent(QEvent *event) override
    {
        update();
        QAbstractButton::leaveEvent(event);
    }
};

// The design's search field: a 76 px white pill with the magnifier in the room's colours, the query in 28 px ink, and the clear key while
// there's text.
class SearchPill : public QWidget {
public:
    SearchPill()
    {
        setObjectName(QStringLiteral("SearchPill"));
        setFixedHeight(76);
        setCursor(Qt::IBeamCursor);
        input = new QLineEdit;
        input->setObjectName(QStringLiteral("DashSearch"));
        input->setFont(theme::font(28, 600));
        input->setFrame(false);
        QPalette pal = input->palette();
        pal.setColor(QPalette::PlaceholderText, QColor(21, 22, 26, 110));
        input->setPalette(pal);
        auto *clear = new SearchClearKey;
        clear->hide();
        auto *row = new QHBoxLayout(this);
        row->setContentsMargins(28 + 28 + 16, 0, 12, 0);
        row->setSpacing(12);
        row->addWidget(input, 1);
        row->addWidget(clear, 0, Qt::AlignVCenter);
        QLineEdit *field = input;
        QObject::connect(input, &QLineEdit::textChanged, clear, [clear](const QString &text) { clear->setVisible(!text.isEmpty()); });
        QObject::connect(clear, &QAbstractButton::clicked, input, [field] {
            field->clear();
            field->setFocus(Qt::MouseFocusReason);
        });
        QObject::connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
    }

    QLineEdit *input;

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setRenderHint(QPainter::SmoothPixmapTransform, true);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(theme::FACE));
        p.drawRoundedRect(QRectF(rect()), height() / 2.0, height() / 2.0);
        p.drawPixmap(QPointF(28, (height() - 28) / 2.0), ambient::icon(QStringLiteral("search"), 28, devicePixelRatioF()));
    }

    void mousePressEvent(QMouseEvent *event) override
    {
        input->setFocus(Qt::MouseFocusReason);
        QWidget::mousePressEvent(event);
    }
};

// A menu that would open on the user's screen: a hidden test run shows none.
void execMenu(QMenu &menu, const QPoint &at)
{
    if (perf_trace::hidden()) {
        perf_trace::mark("menu_not_shown", false);
        return;
    }
    menu.exec(at);
}

}  // namespace

// ------------------------------------------------------------------------------- the sidebar --- //

// ---------------------------------------------------------------------------- the page parts --- //
namespace home {

QString SearchHit::name() const
{
    if (kind == QLatin1String("channel"))
        return stream.name;
    if (kind == QLatin1String("category"))
        return category.name;
    return profile.name;
}

Clickable::Clickable(const QString &objectName, QWidget *parent) : QFrame(parent)
{
    setObjectName(objectName);
    setCursor(Qt::PointingHandCursor);
    // TabFocus, not StrongFocus: a mouse click must not leave a focus ring behind; only keyboard navigation shows one.
    setFocusPolicy(Qt::TabFocus);
    setAttribute(Qt::WA_Hover, true);
}

bool Clickable::hasKbFocus() const
{
    return theme::focusVisible(this);
}

void Clickable::setDown(bool down)
{
    if (down != m_down) {
        m_down = down;
        setProperty("down", down);
        repolish({this});
        stateChanged();
    }
}

void Clickable::enterEvent(QEnterEvent *event)
{
    m_hovered = true;
    stateChanged();
    QFrame::enterEvent(event);
}

void Clickable::leaveEvent(QEvent *event)
{
    m_hovered = false;
    stateChanged();
    QFrame::leaveEvent(event);
}

void Clickable::focusInEvent(QFocusEvent *event)
{
    QFrame::focusInEvent(event);
    stateChanged();
    // Only keyboard-visible focus scrolls the card into view; the ring itself is QSS on theme's focusVisible property.
    if (hasKbFocus())
        ensureVisible(this);
}

void Clickable::focusOutEvent(QFocusEvent *event)
{
    QFrame::focusOutEvent(event);
    stateChanged();
}

void Clickable::mousePressEvent(QMouseEvent *event)
{
    if (event->button() == Qt::LeftButton) {
        m_pressed = true;
        setDown(true);
    }
    QFrame::mousePressEvent(event);
}

void Clickable::mouseMoveEvent(QMouseEvent *event)
{
    if (m_pressed)
        setDown(rect().contains(event->position().toPoint()));  // dragging off the frame visibly un-presses it: an abortable click
    QFrame::mouseMoveEvent(event);
}

void Clickable::mouseReleaseEvent(QMouseEvent *event)
{
    const bool fire = m_pressed && event->button() == Qt::LeftButton && rect().contains(event->position().toPoint());
    m_pressed = false;
    setDown(false);
    QFrame::mouseReleaseEvent(event);
    if (fire)
        emit clicked();
}

void Clickable::keyPressEvent(QKeyEvent *event)
{
    if (isActivateKey(event) && !event->isAutoRepeat()) {
        event->accept();
        emit clicked();
        return;
    }
    QFrame::keyPressEvent(event);
}

FitTitle::FitTitle(double minPx, double maxPx, int weight, double width, double trackingEm, double lineRatio, QWidget *parent)
    : QWidget(parent), m_min(minPx), m_max(maxPx), m_weight(weight), m_width(width), m_tracking(trackingEm)
{
    setAttribute(Qt::WA_TranslucentBackground, true);
    setSizePolicy(QSizePolicy::Ignored, QSizePolicy::Fixed);
    // CSS's line box: the baseline sits half the leading below the box's top, which for a line height under the font's own is above
    // where Qt would put it. The widget reaches down far enough for the descenders.
    const QFontMetricsF fm(theme::display(maxPx, weight, width, trackingEm));
    const double line = maxPx * lineRatio;
    m_baseline = (line + fm.ascent() - fm.descent()) / 2.0;
    const int height = static_cast<int>(std::ceil(m_baseline + fm.descent()));
    m_overhang = std::max(0, height - static_cast<int>(std::lrint(line)));
    setFixedHeight(height);
    m_font = theme::display(maxPx, weight, width, trackingEm);
}

void FitTitle::setText(const QString &text)
{
    if (text == m_text)
        return;
    m_text = text;
    setAccessibleName(text);
    fit();
}

void FitTitle::resizeEvent(QResizeEvent *event)
{
    QWidget::resizeEvent(event);
    fit();
}

void FitTitle::fit()
{
    const int avail = std::max(1, width());
    for (double px = m_max; px >= m_min; px -= 2.0) {
        const QFont f = theme::display(px, m_weight, m_width, m_tracking);
        if (QFontMetricsF(f).horizontalAdvance(m_text) <= avail) {
            m_font = f;
            m_shown = m_text;
            setToolTip(QString());
            update();
            return;
        }
    }
    m_font = theme::display(m_min, m_weight, m_width, m_tracking);
    m_shown = QFontMetrics(m_font).elidedText(m_text, Qt::ElideRight, avail);
    setToolTip(m_text);
    update();
}

void FitTitle::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::TextAntialiasing, true);
    p.setFont(m_font);
    p.setPen(QColor(theme::TEXT_HI));
    p.drawText(QPointF(0, m_baseline), m_shown);
}

HeroProgress::HeroProgress(QWidget *parent) : QWidget(parent)
{
    setFixedSize(300, 13);
    connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
}

void HeroProgress::setFraction(double fraction)
{
    fraction = std::clamp(fraction, 0.0, 1.0);
    if (std::abs(fraction - m_fraction) < 0.001)
        return;
    m_fraction = fraction;
    update();
}

void HeroProgress::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    const double knob = 13.0;
    const double inset = knob / 2.0;
    const QRectF track(inset, 5, width() - 2 * inset, 3);
    p.setBrush(QColor(255, 255, 255, 41));
    p.drawRoundedRect(track, 1.5, 1.5);
    const double x = track.left() + track.width() * m_fraction;
    const QRectF fill(track.left(), track.top(), x - track.left(), track.height());
    QLinearGradient g(track.topLeft(), track.topRight());
    g.setColorAt(0, ambient::room().a());
    g.setColorAt(1, ambient::room().b());
    p.setBrush(g);
    p.drawRoundedRect(fill, 1.5, 1.5);
    const QRectF dot(x - knob / 2.0, 0, knob, knob);
    p.setBrush(QColor(theme::FACE));
    p.drawEllipse(dot);
    p.setBrush(ambient::room().b());
    p.drawEllipse(dot.adjusted(2.5, 2.5, -2.5, -2.5));
}

HeroArt::HeroArt(QWidget *parent) : QWidget(parent)
{
    setAttribute(Qt::WA_TranslucentBackground, true);
}

void HeroArt::setItem(const std::optional<QString> &name, const QString &caption)
{
    if (name == m_name && caption == m_caption && m_logo.isNull())
        return;
    m_name = name;
    m_caption = caption;
    m_logo = QPixmap();
    update();
}

void HeroArt::setLogo(const QPixmap &pixmap)
{
    if (!m_logo.isNull() && pixmap.cacheKey() == m_logo.cacheKey())
        return;
    m_logo = pixmap;
    update();
}

const QPixmap &HeroArt::art()
{
    double dpr = devicePixelRatioF();
    if (dpr == 0)
        dpr = 1.0;
    const int w = width();
    const int h = height();
    const QString name = m_name.value_or(QString());
    const QString key = QStringLiteral("%1x%2@%3:%4:%5:%6")
                            .arg(w)
                            .arg(h)
                            .arg(dpr)
                            .arg(name, m_logo.isNull() ? QStringLiteral("-") : QString::number(m_logo.cacheKey()), m_caption);
    if (key == m_artKey && !m_artPm.isNull())
        return m_artPm;
    QPixmap pm(std::max(1, static_cast<int>(std::lrint(w * dpr))), std::max(1, static_cast<int>(std::lrint(h * dpr))));
    pm.setDevicePixelRatio(dpr);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::TextAntialiasing, true);
    const auto [a, b] = ambient::channelPair(name, m_logo);
    ambient::paintPicture(&p, QRectF(0, 0, w, h), a, b, 8);
    // The mark and "Channel N", bottom left.
    const int disc = 52;
    const QPointF at(20, h - 20 - disc);
    p.drawPixmap(at, ambient::logoDisc(m_logo, name, disc, dpr));
    if (!m_caption.isEmpty()) {
        p.setFont(theme::font(15, 700));
        p.setPen(QColor(Qt::white));
        const QRectF text(at.x() + disc + 12, at.y(), w - (at.x() + disc + 12) - 20, disc);
        p.drawText(text, Qt::AlignVCenter | Qt::AlignLeft, QFontMetrics(p.font()).elidedText(m_caption, Qt::ElideRight, static_cast<int>(text.width())));
    }
    p.end();
    m_artPm = pm;
    m_artKey = key;
    return m_artPm;
}

void HeroArt::paintEvent(QPaintEvent *)
{
    if (!m_name || m_name->isEmpty())
        return;
    QPainter p(this);
    p.drawPixmap(0, 0, art());
}

SpotlightHero::SpotlightHero(QWidget *parent) : QFrame(parent)
{
    setObjectName(QStringLiteral("SpotHero"));

    auto *root = new QHBoxLayout(this);
    root->setContentsMargins(theme::PAGE_GUTTER, 40, theme::PAGE_GUTTER, 0);
    root->setSpacing(72);

    // The left column: eyebrow, title, programme, progress, keys.
    m_textBlock = new QWidget;
    auto *block = new QVBoxLayout(m_textBlock);
    block->setContentsMargins(0, 0, 0, 0);
    block->setSpacing(0);

    auto *eyebrowRow = new QHBoxLayout;
    eyebrowRow->setContentsMargins(0, 0, 0, 0);
    eyebrowRow->setSpacing(16);
    m_live = new QWidget;
    auto *liveRow = new QHBoxLayout(m_live);
    liveRow->setContentsMargins(0, 0, 0, 0);
    liveRow->setSpacing(7);
    liveRow->addWidget(new theme::LiveDot(theme::LIVE, 7), 0, Qt::AlignVCenter);
    auto *liveText = new QLabel(QStringLiteral("Live"));
    liveText->setObjectName(QStringLiteral("SpotLive"));
    liveText->setFont(theme::font(15, 700));
    liveRow->addWidget(liveText, 0, Qt::AlignVCenter);
    m_quality = new QLabel;
    m_quality->setObjectName(QStringLiteral("SpotQuality"));
    m_quality->setFont(theme::font(15, 800));
    m_quality->hide();
    m_eyebrow = new QLabel(QStringLiteral("Featured now"));
    m_eyebrow->setObjectName(QStringLiteral("SpotEyebrow"));
    m_eyebrow->setFont(theme::font(15, 400));
    eyebrowRow->addWidget(m_live, 0, Qt::AlignVCenter);
    eyebrowRow->addWidget(m_quality, 0, Qt::AlignVCenter);
    eyebrowRow->addWidget(m_eyebrow, 0, Qt::AlignVCenter);
    eyebrowRow->addStretch(1);
    block->addLayout(eyebrowRow);
    block->addSpacing(18);

    title = new FitTitle(56, 124, 700, 75, -0.03, 108.0 / 124.0);
    title->setObjectName(QStringLiteral("SpotTitle"));
    title->setText(QStringLiteral("Nothing playing yet"));
    block->addWidget(title);
    block->addSpacing(std::max(0, 22 - title->overhang()));

    // Absolute left and left-to-right: provider names are often right-to-left (Arabic), and would otherwise hug the column's right edge.
    const Qt::Alignment left = Qt::AlignLeft | Qt::AlignAbsolute;
    m_program = new QLabel;
    m_program->setObjectName(QStringLiteral("SpotProgram"));
    m_program->setFont(theme::font(24, 400));
    m_program->setWordWrap(true);
    m_program->setLayoutDirection(Qt::LeftToRight);
    m_program->setAlignment(left);
    block->addWidget(m_program);
    m_sub = new QLabel;
    m_sub->setObjectName(QStringLiteral("SpotSub"));
    m_sub->setFont(theme::font(15, 400));
    m_sub->setWordWrap(true);
    m_sub->setLayoutDirection(Qt::LeftToRight);
    m_sub->setAlignment(left);
    m_sub->hide();
    block->addSpacing(8);
    block->addWidget(m_sub);

    // 11:00 [-----o------] 12:45  53 min left
    m_progressRow = new QWidget;
    auto *progressRow = new QHBoxLayout(m_progressRow);
    progressRow->setContentsMargins(0, 12, 0, 0);
    progressRow->setSpacing(14);
    m_start = new QLabel;
    m_start->setObjectName(QStringLiteral("SpotTime"));
    m_start->setFont(theme::font(15, 400, 100, true));
    m_progress = new HeroProgress;
    m_end = new QLabel;
    m_end->setObjectName(QStringLiteral("SpotTime"));
    m_end->setFont(theme::font(15, 400, 100, true));
    m_left = new QLabel;
    m_left->setObjectName(QStringLiteral("SpotLeft"));
    m_left->setFont(theme::font(15, 400, 100, true));
    progressRow->addWidget(m_start, 0, Qt::AlignVCenter);
    progressRow->addWidget(m_progress, 0, Qt::AlignVCenter);
    progressRow->addWidget(m_end, 0, Qt::AlignVCenter);
    progressRow->addWidget(m_left, 0, Qt::AlignVCenter);
    progressRow->addStretch(1);
    m_progressRow->hide();
    block->addWidget(m_progressRow);
    block->addSpacing(36 - ambient::FaceButton::RING);

    watch = new ambient::FaceButton(QStringLiteral("play"), QStringLiteral("Watch live"), 56);
    watch->setTextPx(16);
    watch->setGlyph(20);
    watch->setCursor(Qt::PointingHandCursor);
    connect(watch, &QAbstractButton::clicked, this, &SpotlightHero::watchClicked);
    fav = new ambient::FaceButton(QStringLiteral("favorite"), QStringLiteral("Favorite"), 56);
    fav->setTextPx(15);
    fav->setGlyph(20);
    fav->setCursor(Qt::PointingHandCursor);
    connect(fav, &QAbstractButton::clicked, this, &SpotlightHero::favoriteClicked);
    guideBtn = new ambient::FaceButton(QStringLiteral("guide"), QStringLiteral("Guide"), 56);
    guideBtn->setTextPx(15);
    guideBtn->setGlyph(20);
    guideBtn->setCursor(Qt::PointingHandCursor);
    connect(guideBtn, &QAbstractButton::clicked, this, &SpotlightHero::guideClicked);
    auto *keys = new QHBoxLayout;
    keys->setContentsMargins(-ambient::FaceButton::RING, 0, 0, 0);
    keys->setSpacing(12 - 2 * ambient::FaceButton::RING);
    keys->addWidget(watch);
    keys->addWidget(fav);
    keys->addWidget(guideBtn);
    keys->addStretch(1);
    block->addLayout(keys);

    artCard = new HeroArt;
    root->addWidget(m_textBlock, 1, Qt::AlignVCenter);
    root->addWidget(artCard, 0, Qt::AlignVCenter);
    syncArt();
}

void SpotlightHero::setFeatured(const std::optional<QString> &name, const QPixmap &logo, const QString &caption)
{
    const bool has = name && !name->isEmpty();
    m_hasContent = has;
    m_name = has ? *name : QString();
    m_logoPix = QPixmap();
    title->setText(has ? textfmt::cleanName(*name) : QStringLiteral("Nothing playing yet"));
    // A channel: "Live" and "Watch live". Empty: a welcome, with a call to action that still does something useful.
    m_live->setVisible(has);
    m_eyebrow->setText(has ? QStringLiteral("Featured now") : QStringLiteral("Welcome"));
    watch->setText(has ? QStringLiteral("Watch live") : QStringLiteral("Browse Live TV"));
    fav->setVisible(has);
    artCard->setItem(has ? name : std::nullopt, caption);
    syncArt();
    if (!logo.isNull())
        setLogo(logo);
    setQuality(has ? tileQuality(*name) : QString());
}

void SpotlightHero::syncArt()
{
    // The picture takes the design's share of the row, 880 of 1808 px at 1920, 16:9, and steps aside when the column beside it would
    // get too narrow for the title.
    const int avail = width() - 2 * theme::PAGE_GUTTER - 72;
    const int w = std::min(880, static_cast<int>(avail * 0.507));
    const bool show = m_hasContent && w >= 420;
    if (show && artCard->width() != w)
        artCard->setFixedSize(w, static_cast<int>(std::lrint(w * 9.0 / 16.0)));
    artCard->setVisible(show);
}

void SpotlightHero::setQuality(const QString &quality)
{
    m_quality->setText(quality);
    m_quality->setStyleSheet(QStringLiteral("color: %1;").arg(quality == QLatin1String("4K") ? theme::GOLD : theme::OK));
    m_quality->setVisible(!quality.isEmpty());
}

void SpotlightHero::setLogo(const QPixmap &logo)
{
    if (logo.isNull())
        return;
    if (!m_logoPix.isNull() && logo.cacheKey() == m_logoPix.cacheKey())
        return;  // a Home revisit re-sends the same cached logo
    m_logoPix = logo;
    artCard->setLogo(logo);
}

void SpotlightHero::setProgram(const QString &program, const QString &sub, std::optional<double> fraction, std::optional<qint64> start,
                               std::optional<qint64> end)
{
    m_program->setText(program);
    m_program->setVisible(!program.isEmpty());
    // "Up next" stays with Live TV's panel: the hero keeps to the design's one programme line, so only the welcome shows a second line.
    m_sub->setText(sub);
    m_sub->setVisible(!sub.isEmpty() && !m_hasContent);
    const bool timed = fraction && start && end && *end > *start;
    if (timed) {
        m_start->setText(hhmm(*start));
        m_end->setText(hhmm(*end));
        m_progress->setFraction(*fraction);
        const long left = std::max(0L, std::lrint((static_cast<double>(*end) - appclock::now()) / 60.0));
        m_left->setText(left >= 60 ? QStringLiteral("%1 h %2 min left").arg(left / 60).arg(left % 60) : QStringLiteral("%1 min left").arg(left));
    }
    m_progressRow->setVisible(timed);
}

void SpotlightHero::resizeEvent(QResizeEvent *event)
{
    QFrame::resizeEvent(event);
    syncArt();
}

BackdropTile::BackdropTile(const QString &name, const QString &quality, const QString &meta, QWidget *parent)
    : QWidget(parent), m_name(name), m_quality(quality), m_meta(meta)
{
    setObjectName(QStringLiteral("BackdropTile"));
    setAttribute(Qt::WA_TranslucentBackground, true);
    setTileWidth(CARD_W);
}

void BackdropTile::setTileWidth(int width)
{
    const int h = static_cast<int>(std::lrint(width * 9.0 / 16.0));
    setFixedSize(width, h + CAPTION_GAP + CAPTION_H);
    update();
}

void BackdropTile::setBackdrop(const QPixmap &pixmap)
{
    if (!m_pix.isNull() && pixmap.cacheKey() == m_pix.cacheKey())
        return;
    m_pix = pixmap;
    update();
}

void BackdropTile::setMeta(const QString &text)
{
    if (text == m_meta)
        return;
    m_meta = text;
    update();
}

void BackdropTile::setState(bool hover, bool down, bool focus)
{
    if (hover != m_hover || down != m_tileDown || focus != m_focus) {
        m_hover = hover;
        m_tileDown = down;
        m_focus = focus;
        update();
    }
}

// The picture with its chips and mark for the current size, dpr and logo: this tile's own slot, else the shared QPixmapCache (the same
// channel on Continue, Favorites and the Favorites page), else rendered once.
const QPixmap &BackdropTile::art()
{
    double dpr = devicePixelRatioF();
    if (dpr == 0)
        dpr = 1.0;
    const int w = width();
    const int h = static_cast<int>(std::lrint(w * 9.0 / 16.0));
    const QString ident = (hasBackdrop() ? QStringLiteral("L%1").arg(m_pix.cacheKey()) : QStringLiteral("A")) + QLatin1Char(':') + m_name;
    const QString key = QStringLiteral("home-tile2:%1x%2@%3:%4:%5").arg(w).arg(h).arg(QString::number(dpr, 'g', 6), m_quality, ident);
    if (m_artKey == key && !m_artPm.isNull())
        return m_artPm;
    ensurePixmapCache();
    QPixmap pm;
    if (!QPixmapCache::find(key, &pm) || pm.isNull()) {
        pm = QPixmap(std::max(1, static_cast<int>(std::lrint(w * dpr))), std::max(1, static_cast<int>(std::lrint(h * dpr))));
        pm.setDevicePixelRatio(dpr);
        pm.fill(Qt::transparent);
        QPainter p(&pm);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setRenderHint(QPainter::TextAntialiasing, true);
        const auto [a, b] = ambient::channelPair(m_name, m_pix);
        ambient::paintPicture(&p, QRectF(0, 0, w, h), a, b, TILE_RADIUS);
        // "Live", top left: a dark pill with the red dot.
        const QFont chipFont = theme::font(11.5, 700);
        const QFontMetricsF cm(chipFont);
        p.setPen(Qt::NoPen);
        const double liveW = 9 + 6 + 6 + cm.horizontalAdvance(QStringLiteral("Live")) + 9;
        const QRectF live(10, 10, liveW, 22);
        p.setBrush(QColor(0, 0, 0, 153));
        p.drawRoundedRect(live, 10.5, 10.5);
        p.setBrush(QColor(theme::LIVE));
        p.drawEllipse(QRectF(live.left() + 9, live.center().y() - 3, 6, 6));
        p.setFont(chipFont);
        p.setPen(QColor(Qt::white));
        p.drawText(QRectF(live.left() + 21, live.top(), live.width() - 21, live.height()), Qt::AlignVCenter | Qt::AlignLeft, QStringLiteral("Live"));
        // The quality, top right.
        if (!m_quality.isEmpty()) {
            const QFont qf = theme::font(11.5, 800);
            const double qw = 8 + QFontMetricsF(qf).horizontalAdvance(m_quality) + 8;
            const QRectF chip(w - 10 - qw, 10, qw, 22);
            p.setPen(Qt::NoPen);
            p.setBrush(QColor(0, 0, 0, 153));
            p.drawRoundedRect(chip, 10.5, 10.5);
            p.setFont(qf);
            p.setPen(QColor(m_quality == QLatin1String("4K") ? theme::GOLD : theme::OK));
            p.drawText(chip, Qt::AlignCenter, m_quality);
        }
        // The mark, bottom left.
        const int disc = w >= 330 ? 38 : 36;
        p.drawPixmap(QPointF(12, h - 12 - disc), ambient::logoDisc(m_pix, m_name, disc, dpr));
        p.end();
        QPixmapCache::insert(key, pm);
    }
    m_artPm = pm;
    m_artKey = key;
    return m_artPm;
}

void BackdropTile::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::TextAntialiasing, true);
    const int w = width();
    const int h = static_cast<int>(std::lrint(w * 9.0 / 16.0));
    p.drawPixmap(0, 0, art());
    const QRectF picture(0, 0, w, h);
    if (m_hover && !m_tileDown) {
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(255, 255, 255, 18));
        p.drawRoundedRect(picture, TILE_RADIUS, TILE_RADIUS);
    }
    if (m_tileDown) {
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(0, 0, 0, 70));
        p.drawRoundedRect(picture, TILE_RADIUS, TILE_RADIUS);
    }
    if (m_focus) {
        p.setPen(QPen(QColor(theme::FACE), 2));
        p.setBrush(Qt::NoBrush);
        p.drawRoundedRect(picture.adjusted(1, 1, -1, -1), TILE_RADIUS - 1, TILE_RADIUS - 1);
    }
    // The caption: the name, and the meta line flush right on the same baseline.
    const QFont nameFont = theme::font(16, 600);
    const QFont metaFont = theme::font(13.5, 400, 100, true);
    const QFontMetricsF nm(nameFont);
    const double baseline = h + CAPTION_GAP + (CAPTION_H + nm.ascent() - nm.descent()) / 2.0;
    double metaW = 0;
    if (!m_meta.isEmpty()) {
        metaW = QFontMetricsF(metaFont).horizontalAdvance(m_meta);
        p.setFont(metaFont);
        p.setPen(QColor(theme::TEXT_FAINT));
        p.drawText(QPointF(w - metaW, baseline), m_meta);
    }
    const int nameRoom = static_cast<int>(w - (metaW > 0 ? metaW + 10 : 0));
    p.setFont(nameFont);
    p.setPen(m_hover || m_focus ? QColor(theme::TEXT_HI) : QColor(0xE6, 0xE8, 0xEC));
    p.setLayoutDirection(Qt::LeftToRight);
    p.drawText(QRectF(0, h + CAPTION_GAP, nameRoom, CAPTION_H), Qt::AlignVCenter | Qt::AlignLeft | Qt::AlignAbsolute,
               QFontMetrics(nameFont).elidedText(textfmt::cleanName(m_name), Qt::ElideRight, nameRoom));
}

TileCard::TileCard(BackdropTile *t) : Clickable(QStringLiteral("TileCol")), tile(t)
{
    auto *cl = new QVBoxLayout(this);
    cl->setContentsMargins(0, 0, 0, 0);
    cl->setSpacing(0);
    cl->addWidget(tile);
}

void TileCard::stateChanged()
{
    tile->setState(m_hovered, m_down, hasKbFocus());
}

SectionHeader::SectionHeader(const QString &text, bool withLink)
{
    auto *row = new QHBoxLayout(this);
    row->setContentsMargins(0, 0, theme::PAGE_GUTTER - ambient::FaceButton::RING, 0);
    row->setSpacing(16);
    title = new QLabel(text);
    title->setObjectName(QStringLiteral("SectionTitle"));
    title->setFont(theme::display(36, 700, 80, -0.015));
    row->addWidget(title);
    row->addStretch(1);
    if (withLink) {
        link = new ambient::FaceButton(QStringLiteral("chevron"), QStringLiteral("See all"), 36);
        link->setObjectName(QStringLiteral("SeeAllKey"));
        link->setTextPx(13);
        link->setGlyph(18);
        link->setIconTrailing(true);
        link->setCursor(Qt::PointingHandCursor);
        connect(link, &QAbstractButton::clicked, this, &SectionHeader::linkClicked);
        row->addWidget(link, 0, Qt::AlignVCenter);
    }
}

void SectionHeader::setText(const QString &text)
{
    title->setText(text);
}

PlaylistCard::PlaylistCard(const QString &name, const QString &meta, bool active, QWidget *parent)
    : Clickable(QStringLiteral("AmPlaylistCard"), parent), m_name(name), m_meta(meta), m_active(active)
{
    setFixedSize(340, 88);
    setCursor(Qt::PointingHandCursor);
    setAccessibleName(name);
    connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
}

void PlaylistCard::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::TextAntialiasing, true);
    const QRectF box = QRectF(rect()).adjusted(0.5, 0.5, -0.5, -0.5);
    const QColor a = ambient::room().a();
    if (m_active) {
        QLinearGradient wash(box.topLeft(), box.topRight());
        QColor c0 = a;
        c0.setAlphaF(m_down ? 0.32f : m_hovered ? 0.30f : 0.24f);
        QColor c1 = a;
        c1.setAlphaF(0.04f);
        wash.setColorAt(0, c0);
        wash.setColorAt(1, c1);
        p.setBrush(wash);
        QColor edge = a;
        edge.setAlphaF(0.5f);
        p.setPen(QPen(edge, 1));
    } else {
        p.setBrush(QColor(255, 255, 255, m_down ? 16 : m_hovered ? 10 : 5));
        p.setPen(QPen(QColor(255, 255, 255, m_hovered ? 46 : 20), 1));
    }
    p.drawRoundedRect(box, 18, 18);
    if (hasKbFocus()) {
        p.setPen(QPen(QColor(theme::FACE), 2));
        p.setBrush(Qt::NoBrush);
        p.drawRoundedRect(QRectF(rect()).adjusted(1, 1, -1, -1), 17, 17);
    }
    const double dpr = devicePixelRatioF() > 0 ? devicePixelRatioF() : 1.0;
    p.drawPixmap(QPointF(18, (height() - 48) / 2.0), ambient::avatar(m_name, 48, dpr, m_active));
    const QFont nameFont = theme::font(17, 700);
    const QFont metaFont = theme::font(13.5, 400);
    const QFontMetricsF nm(nameFont);
    const QFontMetricsF mm(metaFont);
    const double x = 18 + 48 + 16;
    const double room = width() - x - 20;
    const double block = nm.height() + 3 + mm.height();
    const double top = (height() - block) / 2.0;
    p.setFont(nameFont);
    p.setPen(QColor(theme::TEXT_HI));
    p.drawText(QPointF(x, top + nm.ascent()), QFontMetrics(nameFont).elidedText(m_name, Qt::ElideRight, static_cast<int>(room)));
    p.setFont(metaFont);
    p.setPen(QColor(theme::TEXT_DIM));
    p.drawText(QPointF(x, top + nm.height() + 3 + mm.ascent()), QFontMetrics(metaFont).elidedText(m_meta, Qt::ElideRight, static_cast<int>(room)));
}

SearchRow::SearchRow(const SearchHit &hit, bool selected, QWidget *parent) : QFrame(parent), m_hit(hit)
{
    setObjectName(QStringLiteral("SearchRow"));
    setProperty("selected", selected);
    setCursor(Qt::PointingHandCursor);
    setFocusPolicy(Qt::TabFocus);
    setAttribute(Qt::WA_Hover, true);
    setFixedHeight(68);
    m_name = textfmt::cleanName(hit.name());
    const bool channel = hit.kind == QLatin1String("channel");
    // A channel's logo disc, its initials until the logo lands; a category's white disc and a playlist's letter are painted.
    QWidget *disc = nullptr;
    if (channel) {
        m_logoLabel = new QLabel;
        m_logoLabel->setObjectName(QStringLiteral("SearchRowLogo"));
        m_logoLabel->setFixedSize(42, 42);
        m_logoLabel->setPixmap(ambient::logoDisc(QPixmap(), m_name, 42, qApp->devicePixelRatio()));
        disc = m_logoLabel;
        logoUrl = hit.stream.icon;
    } else {
        disc = new QWidget;
        disc->setFixedSize(42, 42);
        disc->setAttribute(Qt::WA_TransparentForMouseEvents, true);
    }
    const Qt::Alignment left = Qt::AlignLeft | Qt::AlignAbsolute;
    auto *titleLabel = new QLabel(elide(m_name, 52));
    titleLabel->setObjectName(QStringLiteral("SearchRowName"));
    titleLabel->setFont(theme::font(17, 600));
    titleLabel->setLayoutDirection(Qt::LeftToRight);
    titleLabel->setAlignment(left);
    titleLabel->setMaximumWidth(640);
    auto *meta = new QLabel(elide(searchMeta(hit), 60));
    meta->setObjectName(QStringLiteral("SearchRowMeta"));
    meta->setFont(theme::font(14));
    meta->setLayoutDirection(Qt::LeftToRight);
    meta->setAlignment(left);
    meta->setMaximumWidth(640);
    auto *col = new QVBoxLayout;
    col->setContentsMargins(0, 0, 0, 0);
    col->setSpacing(3);
    col->addStretch(1);  // the name and meta centred in the row, not spread over it
    if (channel) {
        // The live status sits with the name it describes, not far away at the row's edge.
        auto *nameRow = new QHBoxLayout;
        nameRow->setSpacing(12);
        nameRow->addWidget(titleLabel);
        nameRow->addWidget(new LiveBadge, 0, Qt::AlignVCenter);
        nameRow->addStretch(1);
        col->addLayout(nameRow);
    } else {
        col->addWidget(titleLabel);
    }
    col->addWidget(meta);
    col->addStretch(1);
    auto *row = new QHBoxLayout(this);
    row->setContentsMargins(12, 0, 16, 0);
    row->setSpacing(16);
    row->addWidget(disc);
    row->addLayout(col, 1);
    if (channel) {
        m_hint = new QLabel(QStringLiteral("Enter to watch"));
        m_hint->setObjectName(QStringLiteral("SearchRowHint"));
        m_hint->setFont(theme::font(13));
        m_hint->setVisible(selected);
        row->addWidget(m_hint, 0, Qt::AlignVCenter);
    } else {
        auto *chevron = new QLabel;
        chevron->setPixmap(ambient::icon(QStringLiteral("chevron"), 18, qApp->devicePixelRatio(), QColor(0x5E, 0x62, 0x6A)));
        row->addWidget(chevron, 0, Qt::AlignVCenter);
    }
    connect(&ambient::room(), &ambient::Room::changed, this, [this] {
        if (property("selected").toBool() || m_hit.kind == QLatin1String("category"))
            update();
    });
}

void SearchRow::setLogo(const QPixmap &logo)
{
    // The initials become the channel's real logo, on the same disc as Live TV's rows.
    if (!logo.isNull() && m_logoLabel)
        m_logoLabel->setPixmap(ambient::logoDisc(logo, m_name, 42, devicePixelRatioF()));
}

void SearchRow::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    // Selected: a wash of the room's colour with its 1.5 px edge; hovered: a faint lift.
    const QRectF box = QRectF(rect()).adjusted(0.75, 0.75, -0.75, -0.75);
    if (property("selected").toBool()) {
        const QColor a = ambient::room().a();
        QColor a0 = a;
        a0.setAlphaF(0.24f);
        QColor a1 = a;
        a1.setAlphaF(0.03f);
        QLinearGradient wash(box.topLeft(), box.topRight());
        wash.setColorAt(0, a0);
        wash.setColorAt(1, a1);
        p.setBrush(wash);
        p.setPen(QPen(a, 1.5));
        p.drawRoundedRect(box, 16, 16);
    } else if (underMouse()) {
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(255, 255, 255, 13));
        p.drawRoundedRect(box, 16, 16);
    }
    if (theme::focusVisible(this)) {
        p.setPen(QPen(QColor(theme::FACE), 2));
        p.setBrush(Qt::NoBrush);
        p.drawRoundedRect(QRectF(rect()).adjusted(1, 1, -1, -1), 15, 15);
    }
    const QRectF disc(12, (height() - 42) / 2.0, 42, 42);
    const qreal dpr = devicePixelRatioF();
    if (m_hit.kind == QLatin1String("category")) {
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(theme::FACE));
        p.drawEllipse(disc);
        p.drawPixmap(disc.center() - QPointF(10, 10), ambient::icon(ambient::categoryIcon(m_name), 20, dpr));
    } else if (m_hit.kind == QLatin1String("playlist")) {
        p.drawPixmap(disc.topLeft(), ambient::avatar(m_name, 42, dpr, false));
    }
}

void SearchRow::enterEvent(QEnterEvent *event)
{
    update();
    QFrame::enterEvent(event);
}

void SearchRow::leaveEvent(QEvent *event)
{
    update();
    QFrame::leaveEvent(event);
}

QString SearchRow::key() const
{
    QString id;
    if (m_hit.kind == QLatin1String("channel"))
        id = QString::number(m_hit.stream.id);
    else if (m_hit.kind == QLatin1String("category"))
        id = m_hit.category.id;
    return m_hit.kind + QChar(0x1f) + id + QChar(0x1f) + m_hit.name();
}

void SearchRow::setSelected(bool selected)
{
    if (property("selected").toBool() != selected) {
        setProperty("selected", selected);
        if (m_hint)
            m_hint->setVisible(selected);
        update();
    }
}

void SearchRow::activate()
{
    emit clicked(m_hit);
}

void SearchRow::mouseReleaseEvent(QMouseEvent *event)
{
    const bool fire = event->button() == Qt::LeftButton && rect().contains(event->position().toPoint());
    QFrame::mouseReleaseEvent(event);
    if (fire)
        activate();
}

void SearchRow::keyPressEvent(QKeyEvent *event)
{
    if (isActivateKey(event) && !event->isAutoRepeat()) {
        event->accept();
        activate();
        return;
    }
    QFrame::keyPressEvent(event);
}

void SearchRow::focusInEvent(QFocusEvent *event)
{
    QFrame::focusInEvent(event);
    emit focused(this);
}

ToggleSwitch::ToggleSwitch(bool checked, QWidget *parent) : QWidget(parent), m_checked(checked)
{
    setFixedSize(56 + 2 * RING, 32 + 2 * RING);
    connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
    setCursor(Qt::PointingHandCursor);
    setFocusPolicy(Qt::TabFocus);  // Tab-reachable; TabFocus, so a click leaves no ring behind
    setAttribute(Qt::WA_Hover, true);
}

void ToggleSwitch::setChecked(bool checked)
{
    if (checked == m_checked)
        return;
    m_checked = checked;
    update();
    emit toggled(m_checked);
}

void ToggleSwitch::mouseReleaseEvent(QMouseEvent *event)
{
    if (event->button() == Qt::LeftButton && rect().contains(event->position().toPoint()))
        setChecked(!m_checked);
    QWidget::mouseReleaseEvent(event);
}

void ToggleSwitch::keyPressEvent(QKeyEvent *event)
{
    if (isActivateKey(event) && !event->isAutoRepeat()) {
        event->accept();
        setChecked(!m_checked);
        return;
    }
    QWidget::keyPressEvent(event);
}

void ToggleSwitch::enterEvent(QEnterEvent *event)
{
    update();
    QWidget::enterEvent(event);
}

void ToggleSwitch::leaveEvent(QEvent *event)
{
    update();
    QWidget::leaveEvent(event);
}

void ToggleSwitch::focusInEvent(QFocusEvent *event)
{
    QWidget::focusInEvent(event);
    update();
}

void ToggleSwitch::focusOutEvent(QFocusEvent *event)
{
    QWidget::focusOutEvent(event);
    update();
}

void ToggleSwitch::paintEvent(QPaintEvent *)
{
    // The design's switch: a 56 x 32 track, the room's gradient when on; the same halo and focus ring as a face.
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    const QRectF track = QRectF(rect()).adjusted(RING, RING, -RING, -RING);
    if (underMouse() && isEnabled()) {
        const QRectF halo = track.adjusted(-4, -4, 4, 4);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(255, 255, 255, 41));
        p.drawRoundedRect(halo, halo.height() / 2.0, halo.height() / 2.0);
    }
    ambient::paintSwitch(&p, track, m_checked);
    if (theme::focusVisible(this)) {
        const QRectF ring = track.adjusted(-4, -4, 4, 4);
        p.setPen(QPen(QColor(theme::FACE), 2));
        p.setBrush(Qt::NoBrush);
        p.drawRoundedRect(ring, ring.height() / 2.0, ring.height() / 2.0);
    }
}

void ResizeScroll::resizeEvent(QResizeEvent *event)
{
    QScrollArea::resizeEvent(event);
    emit resized();
}

void HScroll::wheelEvent(QWheelEvent *event)
{
    const QPoint px = event->pixelDelta();
    const QPoint ang = event->angleDelta();
    const int dx = !px.isNull() ? px.x() : ang.x();
    const int dy = !px.isNull() ? px.y() : ang.y();
    int delta = 0;
    if (dx && std::abs(dx) >= std::abs(dy))
        delta = dx;
    else if (event->modifiers() & Qt::ShiftModifier)
        delta = dy ? dy : dx;
    QScrollBar *bar = horizontalScrollBar();
    if (delta && bar->maximum() > bar->minimum()) {
        bar->setValue(bar->value() - delta);
        event->accept();
    } else {
        event->ignore();  // the page scrolls
    }
}

// Home's search field and playlist chip in the window's header, placed by hand so that in a narrow window they give way instead of
// sliding over the page tabs. From the design's layout down, the first that fits: the gaps close, the field narrows, the field turns into
// a round search key, the playlist's name goes, the key goes (the Search tab is a click away), and last the caret, leaving the avatar.
class HeaderToolsBox : public QWidget {
public:
    static constexpr int H = 40;
    static constexpr int PILL_W = 300;         // the design's field
    static constexpr int PILL_TEXT_MIN = 170;  // narrower, the field drops its words and becomes a round key
    static constexpr int GAP = 50;             // the design's gap between the two
    static constexpr int END = 40;             // and to the caption buttons, which the header spaces 24 further
    static constexpr int TIGHT = 12;           // both, once the room runs out
    static constexpr int LEAD = 24;            // always kept clear between the page tabs and the tools
    static constexpr int BORDER = 1;           // the pills' stylesheet border, inside their width on each side
    // A label exactly its text's advance wide cuts off a last letter that reaches past it, like the bold "y": the name gets this much more.
    static constexpr int NAME_SLACK = 4;

    explicit HeaderToolsBox(QWidget *parent) : QWidget(parent) {}

    void setParts(QWidget *pill, QWidget *pillText, QWidget *chip, QWidget *name, QWidget *caret)
    {
        m_pill = pill;
        m_pillText = pillText;
        m_chip = chip;
        m_name = name;
        m_caret = caret;
        refit();
    }

    QSize sizeHint() const override { return {LEAD + PILL_W + GAP + chipWidth(true, true) + END, H}; }
    QSize minimumSizeHint() const override { return {LEAD + chipWidth(false, false) + TIGHT, H}; }

    // The playlist's name changed: the chip's width with it.
    void refit()
    {
        updateGeometry();
        arrange();
    }

protected:
    void resizeEvent(QResizeEvent *event) override
    {
        QWidget::resizeEvent(event);
        arrange();
    }

    bool event(QEvent *event) override
    {
        // A child's size changed, its text or its font once styled: the header asks again, and the parts are placed again.
        if (event->type() == QEvent::LayoutRequest || event->type() == QEvent::Show) {
            updateGeometry();
            arrange();
        }
        return QWidget::event(event);
    }

private:
    int chipWidth(bool named, bool caret) const
    {
        if (!m_chip)
            return 0;
        // The chip's row inside its border: 5 in, the 30 px avatar, 10 before each of the name and the caret, 12 out (5 round the
        // avatar alone). The row's spare pixels go to the name, the only part that can grow.
        int w = 2 * BORDER + 5 + 30;
        if (named)
            w += 10 + m_name->sizeHint().width() + NAME_SLACK;
        if (caret)
            w += 10 + 14;
        return w + (named || caret ? 12 : 5);
    }

    void arrange()
    {
        if (!m_chip)
            return;
        const int w = width() - LEAD;
        bool words = true, pill = true, named = true, caret = true;
        int gap = GAP, end = END, pillW = PILL_W;
        const auto need = [&] { return (pill ? pillW + gap : 0) + chipWidth(named, caret) + end; };
        if (need() > w) {
            // The gaps close first, in proportion, down to TIGHT each.
            const int spare = w - (PILL_W + chipWidth(true, true) + 2 * TIGHT);
            gap = end = TIGHT;
            if (spare > 0) {
                gap += spare * (GAP - TIGHT) / (GAP + END - 2 * TIGHT);
                end = w - PILL_W - gap - chipWidth(true, true);
            } else {
                pillW = w - chipWidth(true, true) - 2 * TIGHT;  // then the field narrows
                if (pillW < PILL_TEXT_MIN) {
                    words = false;
                    pillW = H;
                }
            }
        }
        if (need() > w)
            named = false;
        if (need() > w)
            pill = false;
        if (need() > w)
            caret = false;
        const int chipW = chipWidth(named, caret);
        const int y = (height() - H) / 2;
        const int chipX = width() - end - chipW;  // from the right edge: the lead stays on the left
        m_chip->setGeometry(chipX, y, chipW, H);
        m_name->setVisible(named);
        m_caret->setVisible(caret);
        m_chip->layout()->setContentsMargins(5, 0, named || caret ? 12 : 5, 0);
        m_pill->setVisible(pill);
        if (pill) {
            m_pill->setGeometry(chipX - gap - pillW, y, pillW, H);
            m_pillText->setVisible(words);
            const int in = words ? 16 : (H - 2 * BORDER - 18) / 2;  // a round key centres the glass inside its border
            m_pill->layout()->setContentsMargins(in, 0, in, 0);
        }
    }

    QWidget *m_pill = nullptr;
    QWidget *m_pillText = nullptr;
    QWidget *m_chip = nullptr;
    QWidget *m_name = nullptr;
    QWidget *m_caret = nullptr;
};

}  // namespace home

using home::Clickable;
using home::SearchHit;
using home::SearchRow;
using home::SectionHeader;
using home::SpotlightHero;
using home::TileCard;
using home::ToggleSwitch;

// ------------------------------------------------------------------------------- the HomePage --- //
HomePage::HomePage(const QString &version, LogoLoader logoLoader, QWidget *parent) : QWidget(parent), m_logoLoader(std::move(logoLoader))
{
    setObjectName(QStringLiteral("HomePage"));
    auto *root = new QHBoxLayout(this);
    root->setContentsMargins(0, 0, 0, 0);
    root->setSpacing(0);
    buildSidebar(version);  // the header's page links: the window's header hosts them (navBar)
    perf_trace::mark("home_sidebar");
    root->addWidget(buildContent(), 1);
    m_navHome->setChecked(true);
    showPage(PAGE_DASH);
}

QWidget *HomePage::buildSidebar(const QString &version)
{
    // The header's page links: Home, Live TV, Favorites, Search and Settings, with the room's underline gliding to the current one. The
    // TV Guide has no link of its own: the Home hero's "Guide" reaches it. The sidebar's fold is gone with the sidebar; its parts stay
    // as hidden stand-ins for the benches that poke them.
    auto *bar = new QFrame;
    bar->setObjectName(QStringLiteral("HeaderNav"));
    m_sidebar = bar;
    m_sidebarAnim = new motion::ClockAnimation(this, 260, [](double) {}, [] {});
    auto *row = new QHBoxLayout(bar);
    row->setContentsMargins(0, 0, 0, 0);
    row->setSpacing(30);

    m_brandBox = new QWidget(bar);
    m_brandBox->hide();
    m_brandFx = new QGraphicsOpacityEffect(m_brandBox);
    m_brandFx->setEnabled(false);
    m_brandBox->setGraphicsEffect(m_brandFx);
    m_brandFade = new motion::ClockAnimation(this, 240, [this](double value) { m_brandFx->setOpacity(value); }, [this] { m_brandFx->setEnabled(false); });

    m_navGroup = new QButtonGroup(this);
    m_navGroup->setExclusive(true);
    m_navHome = new NavButton(QStringLiteral("home"), QStringLiteral("Home"));
    connect(m_navHome, &QPushButton::clicked, this, &HomePage::onNavHome);
    m_navLive = new NavButton(QStringLiteral("live"), QStringLiteral("Live TV"));
    connect(m_navLive, &QPushButton::clicked, this, &HomePage::goLive);
    m_navFav = new NavButton(QStringLiteral("star"), QStringLiteral("Favorites"));
    connect(m_navFav, &QPushButton::clicked, this, [this] { showPage(PAGE_FAV); });
    m_navSearch = new NavButton(QStringLiteral("search"), QStringLiteral("Search"));
    connect(m_navSearch, &QPushButton::clicked, this, &HomePage::openSearch);
    m_navSettings = new NavButton(QStringLiteral("settings"), QStringLiteral("Settings"));
    connect(m_navSettings, &QPushButton::clicked, this, [this] { showPage(PAGE_SETTINGS); });
    for (NavButton *button : {m_navHome, m_navLive, m_navFav, m_navSearch, m_navSettings}) {
        m_navGroup->addButton(button);
        row->addWidget(button);
    }

    m_verLabel = new QLabel(QStringLiteral("v") + version, bar);
    m_verLabel->hide();
    m_navPill = new NavPill(bar, m_navGroup);
    m_navButtons = {m_navHome, m_navLive, m_navFav, m_navSearch, m_navSettings};
    return bar;
}

void HomePage::onNavHome()
{
    showPage(PAGE_DASH);
    emit homeRequested();  // the host refreshes the dashboard: recents, favourites and hero may have changed meanwhile
}

void HomePage::onCollapseClicked()
{
    m_liveFolded = false;  // the user's choice now: leave it alone
    toggleCollapsed(true);
}

// The sidebar's fold is gone with the sidebar: the header's links never fold. The flag stays for the benches that read it.
void HomePage::toggleCollapsed(bool animate)
{
    Q_UNUSED(animate);
    m_collapsed = !m_collapsed;
}

void HomePage::setBrandVisible(bool on, bool fade)
{
    m_brandFade->stop();
    m_brandFx->setEnabled(fade);
    if (fade)
        m_brandFx->setOpacity(0.0);
    m_brandBox->setVisible(on);
    if (fade)
        m_brandFade->start();
}

// Before the sidebar glides to width target: gives the page its final size under a FoldCover. Not over a page showing the GL video, since a
// picture of it would stand still: that one just reflows at every step.
void HomePage::beginFoldCover(int target)
{
    if (m_foldCover) {  // reversing: the same two pictures
        m_stack->setGeometry(target, 0, width() - target, height());
        return;
    }
    QWidget *page = m_stack->currentWidget();
    const int current = m_sidebar->width();
    if (!page || current == target || !isVisible())
        return;
    const QList<QOpenGLWidget *> videos = page->findChildren<QOpenGLWidget *>();
    for (const QOpenGLWidget *video : videos)
        if (video->isVisible())
            return;
    motion::finishCrossfade(m_stack);
    const QPixmap before = motion::snapshot(page);
    layout()->setEnabled(false);  // or the page would follow the sidebar
    m_stack->setGeometry(target, 0, width() - target, height());
    QCoreApplication::sendPostedEvents(nullptr, QEvent::LayoutRequest);
    const QPixmap after = motion::snapshot(page);
    m_foldCover = new FoldCover(this, target < current ? after : before, target < current ? before : after, SIDEBAR_W_COLLAPSED, SIDEBAR_W, foldPins(page));
    m_foldCover->setEdge(current);
    m_foldCover->raise();
    m_sidebar->raise();
    m_foldCover->show();
}

// What stays put on page as the sidebar folds: the parts of it anchored to the right. A rect reaches left of them by as much as the
// sliding picture of them can move, so that stays under the rect; it isn't a pin if that would cover what's on the left of its row.
QList<QRect> HomePage::foldPins(QWidget *page)
{
    const int span = SIDEBAR_W - SIDEBAR_W_COLLAPSED;
    const auto pin = [&](const QList<QWidget *> &anchors, QWidget *leftOf, QWidget *band, int room = 8) -> std::optional<QRect> {
        const QPoint topLeft = band->mapTo(this, QPoint(0, 0));
        int left = std::numeric_limits<int>::max();
        for (QWidget *a : anchors)
            left = std::min(left, a->mapTo(this, QPoint(0, 0)).x());
        left -= span + room;
        // Where what's on the left ends when the page is at its narrowest.
        const int taken = leftOf->mapTo(page, QPoint(leftOf->width(), 0)).x() + SIDEBAR_W;
        const QRect rect = QRect(left, topLeft.y(), width() - left, band->height()).intersected(this->rect());
        if (left > taken && !rect.isEmpty())
            return rect;
        return std::nullopt;
    };
    QList<std::optional<QRect>> pins;
    if (page == m_stack->widget(PAGE_DASH)) {
        QList<QWidget *> anchors;
        for (QWidget *w : {static_cast<QWidget *>(m_hero->artCard)})
            if (w->isVisible())
                anchors.append(w);
        if (!anchors.isEmpty())
            pins.append(pin(anchors, m_hero->title->parentWidget(), m_hero, 64));  // 64: the art card's shadow
        for (SectionHeader *header : {m_recentSection, m_favSection, m_trendSection})
            if (header->isVisible() && header->link)
                pins.append(pin({header->link}, header->title, header));
    } else if (page == m_guide) {
        pins.append(pin({m_guide->filterChip()}, m_guide->subtitle(), m_guide->filterChip()));
    }
    QList<QRect> out;
    for (const std::optional<QRect> &rect : std::as_const(pins))
        if (rect)
            out.append(*rect);
    return out;
}

void HomePage::endFoldCover()
{
    // The real page takes over: the same pixels once the sidebar has landed.
    FoldCover *cover = std::exchange(m_foldCover, nullptr);
    if (cover) {
        cover->hide();
        cover->deleteLater();
        layout()->setEnabled(true);
        layout()->invalidate();
        layout()->activate();
    }
}

void HomePage::resizeEvent(QResizeEvent *event)
{
    QWidget::resizeEvent(event);
    endFoldCover();  // the pictures no longer match the window
}

void HomePage::onSidebarWidth(double width)
{
    const int w = static_cast<int>(width);
    if (w >= 0)
        return;  // no fold to follow: the header's links keep their width
    if (m_foldCover)
        m_foldCover->setEdge(w);
    else
        QCoreApplication::sendPostedEvents(nullptr, QEvent::LayoutRequest);  // the page moves in this frame, not in one of its own
    // Unfolding: bring the logo and wordmark in, fading, as soon as the row has room for them beside the expand button, not at the end.
    if (!m_collapsed && !m_brandBox->isVisible() && w >= BRAND_ROOM_W)
        setBrandVisible(true, true);
}

void HomePage::onSidebarAnimDone()
{
    endFoldCover();
    if (!m_collapsed && !m_brandBox->isVisible())
        setBrandVisible(true, true);
}

// ------------------------------------------------------------------------------ the content --- //
QWidget *HomePage::buildContent()
{
    m_stack = new QStackedWidget;
    m_stack->addWidget(buildDashboard());  // PAGE_DASH
    perf_trace::mark("home_dashboard");
    m_livePlaceholder = new QWidget;
    m_stack->addWidget(m_livePlaceholder);       // PAGE_LIVE
    m_stack->addWidget(buildFavoritesPage());    // PAGE_FAV
    perf_trace::mark("home_favorites");
    m_stack->addWidget(buildSearchPage());       // PAGE_SEARCH
    perf_trace::mark("home_search");
    m_stack->addWidget(buildSettingsPage());     // PAGE_SETTINGS
    perf_trace::mark("home_settings");
    m_guide = new EpgGuide;                      // PAGE_GUIDE
    connect(m_guide, &EpgGuide::channelChosen, this, &HomePage::channelChosen);
    connect(m_guide, &EpgGuide::epgRequested, this, &HomePage::guideEpgRequested);
    connect(m_guide, &EpgGuide::listRequested, this, &HomePage::goLive);
    m_stack->addWidget(m_guide);
    perf_trace::mark("home_guide");
    return m_stack;
}

void HomePage::showPage(int index)
{
    // For the startup checks: which page the window opens on, and every change after.
    perf_trace::mark(index == PAGE_LIVE ? "page_live" : index == PAGE_DASH ? "page_home" : "page_other", false);
    endFoldCover();
    // If focus sits on the page being hidden, park it on the stack first: otherwise Qt forwards it, as a Tab focus change, to the next
    // focusable card on the incoming page, with a stray ring and an auto-scroll.
    const QWidget *current = m_stack->currentWidget();
    const int currentIndex = m_stack->currentIndex();
    const QWidget *focused = QApplication::focusWidget();
    if (index != currentIndex && current && focused && current->isAncestorOf(focused))
        m_stack->setFocus(Qt::OtherFocusReason);
    // A quick cross-fade between sidebar pages, never when the Live TV page, which hosts the GL video, is leaving or arriving: grabbing a
    // QOpenGLWidget is slow, and the video must never sit under an overlay.
    motion::crossfade(m_stack, index, 150, currentIndex != PAGE_LIVE && index != PAGE_LIVE);
    if (m_headerTools && m_headerTools->parentWidget() != this)
        m_headerTools->setVisible(index == PAGE_DASH);
    syncRoom();
}

// The showing page's lights, where the design puts them, and how far it has scrolled, for the header.
void HomePage::syncRoom()
{
    const int index = m_stack->currentIndex();
    ambient::Glow glow;
    QScrollArea *scroll = nullptr;
    switch (index) {
    case PAGE_DASH:
        glow = ambient::Glow::at(68, 34, 1.2, 1880.0 / 1080.0);
        scroll = m_dashScroll;
        break;
    case PAGE_LIVE:
        glow = m_liveGlow;
        break;
    case PAGE_FAV:
        glow = ambient::Glow::at(30, 6, 1.4);
        scroll = m_favScroll;
        break;
    case PAGE_SEARCH:
        glow = ambient::Glow::at(78, 20, 1.3);
        break;
    case PAGE_SETTINGS:
        glow = ambient::Glow::at(80, 30, 1.3, 1320.0 / 1080.0);
        scroll = m_settingsScroll;
        break;
    default:
        glow = ambient::Glow::at(22, 18, 1.3);
        break;
    }
    ambient::room().setGlow(glow);
    ambient::room().setScrollY(scroll ? scroll->verticalScrollBar()->value() : 0);
}

void HomePage::setLiveGlow(const ambient::Glow &glow)
{
    m_liveGlow = glow;
    if (m_stack->currentIndex() == PAGE_LIVE)
        ambient::room().setGlow(glow);
}

void HomePage::trackScroll(QScrollArea *scroll, int page)
{
    connect(scroll->verticalScrollBar(), &QScrollBar::valueChanged, this, [this, page](int value) {
        if (m_stack->currentIndex() == page)
            ambient::room().setScrollY(value);
    });
}

void HomePage::setLivePage(QWidget *widget)
{
    m_stack->removeWidget(m_livePlaceholder);
    m_stack->insertWidget(PAGE_LIVE, widget);
    m_livePlaceholder->deleteLater();
    m_livePlaceholder = widget;
}

void HomePage::showLive()
{
    m_navLive->setChecked(true);
    showPage(PAGE_LIVE);
}

void HomePage::goLive()
{
    // Sidebar or carousel-link navigation to Live TV: unlike showLive, this also tells the host, so it can focus the video.
    showLive();
    emit liveTvRequested();
}

void HomePage::setChromeVisible(bool visible)
{
    endFoldCover();
    m_sidebar->setVisible(visible);
}

void HomePage::showDashboard()
{
    m_navHome->setChecked(true);
    showPage(PAGE_DASH);
}

QWidget *HomePage::page(int index) const
{
    return m_stack->widget(index);
}

QScrollArea *HomePage::favoritesScroll() const
{
    return m_favScroll;
}

int HomePage::currentPage() const
{
    return m_stack->currentIndex();
}

void HomePage::openGuide()
{
    // The Guide has no sidebar entry of its own: it's reached from the Home hero and keeps "Live TV" highlighted.
    m_navLive->setChecked(true);
    showPage(PAGE_GUIDE);
    emit guideRequested();
}

void HomePage::openFavorites()
{
    m_navFav->setChecked(true);
    showPage(PAGE_FAV);
}

void HomePage::openSettings()
{
    m_navSettings->setChecked(true);
    showPage(PAGE_SETTINGS);
}

void HomePage::openSearch()
{
    m_navSearch->setChecked(true);
    showPage(PAGE_SEARCH);
    emit searchIndexRequested();
    m_searchInput->setFocus();
    m_searchInput->selectAll();
}

void HomePage::setRowLogoSource(LogoLookup lookup, LogoRequest request)
{
    m_rowLogoLookup = lookup;
    m_rowLogoRequest = request;
    m_guide->setLogoSource(std::move(lookup), std::move(request));
}

void HomePage::rowLogoArrived(const QString &url)
{
    m_guide->logoArrived(url);
    if (!m_rowLogoLookup)
        return;
    for (const QPointer<SearchRow> &row : std::as_const(m_searchRows))
        if (row && row->logoUrl == url)
            row->setLogo(m_rowLogoLookup(url));
}

void HomePage::setGuideChannels(const QList<Stream> &channels)
{
    m_guide->setChannels(channels);
}

void HomePage::setGuideProgrammes(qint64 streamId, const QList<Programme> &programmes)
{
    m_guide->setProgrammes(streamId, programmes);
}

void HomePage::setGuideCurrent(std::optional<qint64> streamId)
{
    m_guide->setCurrent(streamId);
}

// ---------------------------------------------------------------------------- the dashboard --- //
QWidget *HomePage::buildDashboard()
{
    m_dashScroll = pageScroll(new QScrollArea);
    trackScroll(m_dashScroll, PAGE_DASH);
    auto *content = new SolidContent(theme::APP_BG);
    content->setObjectName(QStringLiteral("DashContent"));
    auto *body = new QVBoxLayout(content);
    body->setContentsMargins(0, 0, 0, 72);
    body->setSpacing(0);

    // The hero: the featured channel over the room's glow.
    m_hero = new SpotlightHero;
    connect(m_hero, &SpotlightHero::watchClicked, this, &HomePage::onHeroClicked);
    connect(m_hero, &SpotlightHero::guideClicked, this, &HomePage::openGuide);
    connect(m_hero, &SpotlightHero::favoriteClicked, this, &HomePage::favoriteToggled);
    body->addWidget(m_hero);
    buildHeaderTools();

    // The shelves run to the window's right edge, under a fade; their titles keep the page gutter on both sides.
    auto *rows = new QWidget;
    auto *rb = new QVBoxLayout(rows);
    rb->setContentsMargins(theme::PAGE_GUTTER, 64, 0, 0);
    rb->setSpacing(64);

    const int tileMid = ROW_PAD_Y + CARD_H / 2;  // the paddles centred on the pictures
    m_recentSection = new SectionHeader(QStringLiteral("Continue watching"), true);
    connect(m_recentSection, &SectionHeader::linkClicked, this, &HomePage::goLive);
    std::tie(m_recentRow, m_recentStrip) = hScroller(TILE_H + 2 * ROW_PAD_Y + 4, tileMid);
    m_recentBlock = sectionBlock(m_recentSection, {m_recentRow});
    rb->addWidget(m_recentBlock);

    m_favSection = new SectionHeader(QStringLiteral("Your favorites"), true);
    connect(m_favSection, &SectionHeader::linkClicked, this, &HomePage::openFavorites);
    std::tie(m_favRow, m_favStrip) = hScroller(TILE_H + 2 * ROW_PAD_Y + 4, tileMid);
    EmptyState::Options framed;
    framed.framed = true;
    framed.topMargin = 18;
    m_favEmpty = new EmptyState(QStringLiteral("star"), QStringLiteral("No favorites yet"),
                                QStringLiteral("Star a channel in Live TV (right-click → Favorite) to pin it here"), QString(), nullptr, framed);
    rb->addWidget(sectionBlock(m_favSection, {m_favRow, m_favEmpty}));

    m_trendSection = new SectionHeader(QStringLiteral("More channels"), true);
    connect(m_trendSection, &SectionHeader::linkClicked, this, &HomePage::goLive);
    std::tie(m_trendRow, m_trendStrip) = hScroller(TILE_H + 2 * ROW_PAD_Y + 4, tileMid);
    m_trendBlock = sectionBlock(m_trendSection, {m_trendRow});
    rb->addWidget(m_trendBlock);
    m_trendBlock->hide();

    std::tie(m_playlistRow, m_playlistStrip) = hScroller(88 + 2 * ROW_PAD_Y + 4, ROW_PAD_Y + 44, 16);
    rb->addWidget(sectionBlock(new SectionHeader(QStringLiteral("Your playlists")), {m_playlistRow}));

    body->addWidget(rows);
    body->addStretch(1);
    m_dashScroll->setWidget(content);
    return m_dashScroll;
}

// Home's search field and playlist chip, in the window's header: white pills, the room's colours inside. Shown on Home only.
void HomePage::buildHeaderTools()
{
    // Owned here, hidden, until the window's header adopts it (TitleBar::setTrailing).
    m_headerTools = new home::HeaderToolsBox(this);
    m_headerTools->setObjectName(QStringLiteral("HeaderTools"));
    m_headerTools->hide();
    m_headerTools->installEventFilter(this);
    m_searchPill = new Clickable(QStringLiteral("SpotSearchPill"), m_headerTools);
    m_searchPill->setFixedHeight(40);
    m_searchPill->setCursor(Qt::IBeamCursor);
    m_searchPill->setToolTip(QStringLiteral("Search  (channels, categories, playlists)"));
    connect(m_searchPill, &Clickable::clicked, this, &HomePage::openSearch);
    auto *spRow = new QHBoxLayout(m_searchPill);
    spRow->setContentsMargins(16, 0, 16, 0);
    spRow->setSpacing(10);
    m_searchIcon = new QLabel;
    m_searchIcon->setFixedSize(18, 18);
    auto *spText = new QLabel(QStringLiteral("Search channels…"));
    spText->setObjectName(QStringLiteral("SpotSearchText"));
    spText->setFont(theme::font(14, 400));
    spRow->addWidget(m_searchIcon, 0, Qt::AlignVCenter);
    spRow->addWidget(spText, 1, Qt::AlignVCenter);
    m_profileChip = new Clickable(QStringLiteral("SpotProfileChip"), m_headerTools);
    m_profileChip->setFixedHeight(40);
    m_profileChip->setCursor(Qt::PointingHandCursor);
    m_profileChip->setToolTip(QStringLiteral("Switch playlist"));
    connect(m_profileChip, &Clickable::clicked, this, &HomePage::openProfileMenu);
    auto *pcRow = new QHBoxLayout(m_profileChip);
    pcRow->setContentsMargins(5, 0, 12, 0);
    pcRow->setSpacing(10);
    m_profileAvatar = new QLabel;
    m_profileAvatar->setFixedSize(30, 30);
    m_profileName = new QLabel(QStringLiteral("—"));
    m_profileName->setObjectName(QStringLiteral("SpotProfileName"));
    m_profileName->setFont(theme::font(14, 700));
    m_profileCaret = new QLabel;
    m_profileCaret->setFixedSize(14, 14);
    pcRow->addWidget(m_profileAvatar, 0, Qt::AlignVCenter);
    pcRow->addWidget(m_profileName, 0, Qt::AlignVCenter);
    pcRow->addWidget(m_profileCaret, 0, Qt::AlignVCenter);
    m_headerTools->setParts(m_searchPill, spText, m_profileChip, m_profileName, m_profileCaret);
    syncHeaderTools();
    connect(&ambient::room(), &ambient::Room::changed, this, &HomePage::syncHeaderTools);
}

// The header tools' pictures in the room's colours: the search glass, the playlist's lit letter and the caret.
void HomePage::syncHeaderTools()
{
    if (!m_headerTools)
        return;
    const qreal dpr = m_headerTools->devicePixelRatioF() > 0 ? m_headerTools->devicePixelRatioF() : 1.0;
    m_searchIcon->setPixmap(ambient::icon(QStringLiteral("search"), 18, dpr));
    m_profileCaret->setPixmap(ambient::icon(QStringLiteral("chevron_down"), 14, dpr));
    m_profileAvatar->setPixmap(ambient::avatar(m_activeName.isEmpty() ? QStringLiteral("?") : m_activeName, 30, dpr, true));
}

QWidget *HomePage::headerTools() const
{
    return m_headerTools;
}

void HomePage::onHeroClicked()
{
    if (m_hero->hasContent())
        emit continueRequested();
    else
        goLive();
}

// The profile switcher, popped under the hero's profile chip.
void HomePage::openProfileMenu()
{
    QMenu menu(this);
    menu.setMinimumWidth(250);
    menu.setProperty("menuIconPx", 30);  // each playlist's letter disc
    addHeader(&menu, QStringLiteral("Playlists"), QStringLiteral("%1 saved on this PC").arg(m_profiles.size()),
              m_profiles.isEmpty() ? QString() : QString::number(m_profiles.size()));
    // Drawn glyphs, never text symbols: U+FF0B "＋" isn't in either bundled font and renders as a tofu box.
    for (const config::Profile &profile : std::as_const(m_profiles)) {
        const bool active = profile.name == m_activeName;
        QAction *act = menu.addAction(QIcon(ambient::avatar(profile.name, 30, devicePixelRatioF(), active)), profile.name);
        act->setCheckable(true);
        act->setChecked(active);
        connect(act, &QAction::triggered, this, [this, profile] { emit profileChosen(profile); });
    }
    menu.addSeparator();
    QAction *add = menu.addAction(ambient::qicon(QStringLiteral("add"), 18), QStringLiteral("Add playlist"));
    connect(add, &QAction::triggered, this, &HomePage::addProfileRequested);
    Clickable *chip = m_profileChip;
    execMenu(menu, chip->mapToGlobal(QPoint(0, chip->height() + 4)));
}

// ---------------------------------------------------------------------------- the favorites --- //
QWidget *HomePage::buildFavoritesPage()
{
    m_favScroll = pageScroll(new home::ResizeScroll);
    trackScroll(m_favScroll, PAGE_FAV);
    m_favScroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    connect(m_favScroll, &home::ResizeScroll::resized, this, [this] { relayoutFavorites(); });
    auto *content = new SolidContent(theme::APP_BG);
    content->setObjectName(QStringLiteral("DashContent"));
    auto *body = new QVBoxLayout(content);
    body->setContentsMargins(theme::PAGE_GUTTER, theme::PAGE_TOP, theme::PAGE_GUTTER, 30);
    body->setSpacing(32);
    body->addWidget(pageHeader(QStringLiteral("Favorites"), QStringLiteral(" "), &m_favPageSub));
    m_favGrid = new QGridLayout;
    m_favGrid->setContentsMargins(0, 0, 0, 0);
    m_favGrid->setHorizontalSpacing(FAV_GAP);
    m_favGrid->setVerticalSpacing(FAV_ROW_GAP);
    auto *host = new QWidget;
    host->setLayout(m_favGrid);
    body->addWidget(host);
    m_favPageEmpty = new EmptyState(QStringLiteral("star"), QStringLiteral("No favorites yet"),
                                    QStringLiteral("Right-click a channel in Live TV and choose Favorite to pin it here"), QStringLiteral("Browse Live TV"));
    connect(m_favPageEmpty, &EmptyState::actionClicked, this, &HomePage::goLive);
    body->addWidget(m_favPageEmpty);
    body->addStretch(1);
    m_favScroll->setWidget(content);
    return m_favScroll;
}

// Reflows the Favorites grid: as many columns as fit tiles of at least 300 px, the tiles sharing the width between them.
void HomePage::relayoutFavorites(bool force)
{
    const int avail = m_favScroll->viewport()->width() - 2 * theme::PAGE_GUTTER;
    const int cols = std::max(1, static_cast<int>(std::floor(static_cast<double>(avail + FAV_GAP) / (300 + FAV_GAP))));
    const int tileW = std::max(160, (avail - (cols - 1) * FAV_GAP) / cols);
    if (cols == m_favCols && tileW == m_favTileW && !force)
        return;
    m_favCols = cols;
    m_favTileW = tileW;
    // Take before adding: re-adding a widget still in the grid would leave a stale cell behind.
    while (m_favGrid->count())
        delete m_favGrid->takeAt(0);
    for (int c = 0; c < m_favGrid->columnCount(); ++c)
        m_favGrid->setColumnStretch(c, 0);
    int i = 0;
    for (const QPointer<TileCard> &tile : std::as_const(m_favTiles)) {
        if (tile) {
            tile->tile->setTileWidth(tileW);
            m_favGrid->addWidget(tile, i / cols, i % cols);
        }
        ++i;
    }
    // An empty trailing column soaks up the rounding.
    m_favGrid->setColumnStretch(cols, 1);
}

// ------------------------------------------------------------------------------- the search --- //
QWidget *HomePage::buildSearchPage()
{
    auto *page = new QWidget;
    page->setObjectName(QStringLiteral("DashContent"));
    // One reading column on the page keyline, capped at PAGE_MEASURE: a 1,300px-wide result row made the eye jump from name to chip.
    auto *outer = new QHBoxLayout(page);
    outer->setContentsMargins(0, 0, 0, 0);
    outer->setSpacing(0);
    auto *column = new QWidget;
    column->setMaximumWidth(theme::PAGE_MEASURE + 2 * theme::PAGE_GUTTER);
    outer->addWidget(column, 1);
    outer->addStretch(0);
    auto *body = new QVBoxLayout(column);
    body->setContentsMargins(theme::PAGE_GUTTER, 32, theme::PAGE_GUTTER, 24);
    body->setSpacing(0);
    // No page title: the field is the page's heading.
    auto *pill = new SearchPill;
    m_searchInput = pill->input;
    m_searchInput->setPlaceholderText(QStringLiteral("Search channels, categories and playlists…"));
    // Debounced: typing only restarts the timer; the scan and the result-row rebuild run once the user pauses.
    m_searchTimer = new QTimer(this);
    m_searchTimer->setSingleShot(true);
    m_searchTimer->setInterval(SEARCH_DEBOUNCE_MS);
    connect(m_searchTimer, &QTimer::timeout, this, &HomePage::runSearch);
    connect(m_searchInput, &QLineEdit::textChanged, this, &HomePage::onSearchText);
    // Up and Down move the result cursor, Enter opens it, Esc clears.
    m_searchInput->installEventFilter(this);
    body->addWidget(pill);
    body->addSpacing(22);

    // All, Channels, Categories, Playlists: outlined pills, the chosen one white.
    auto *filterRow = new QHBoxLayout;
    filterRow->setSpacing(10);
    m_filterGroup = new QButtonGroup(this);
    m_filterGroup->setExclusive(true);
    int index = 0;
    for (const auto &[label, key] : searchFilters()) {
        auto *chip = new QPushButton(label);
        chip->setObjectName(QStringLiteral("SearchChip"));
        chip->setCheckable(true);
        chip->setCursor(Qt::PointingHandCursor);
        chip->setFixedHeight(40);
        chip->setFont(theme::font(15, index == 0 ? 800 : 600));
        connect(chip, &QPushButton::toggled, chip, [chip](bool on) { chip->setFont(theme::font(15, on ? 800 : 600)); });
        chip->setChecked(index == 0);
        const QString k = key;
        connect(chip, &QPushButton::clicked, this, [this, k] { setSearchFilter(k); });
        m_filterGroup->addButton(chip);
        filterRow->addWidget(chip);
        m_filterChips.insert(key, chip);
        ++index;
    }
    filterRow->addStretch(1);
    m_searchCount = new QLabel(QString());
    m_searchCount->setObjectName(QStringLiteral("SearchCount"));
    m_searchCount->setFont(theme::font(15, 400, 100, true));
    filterRow->addWidget(m_searchCount, 0, Qt::AlignVCenter);
    body->addLayout(filterRow);

    // One EmptyState for "Find anything" and "No matches": setContent swaps the composition.
    EmptyState::Options hintOptions;
    hintOptions.topMargin = 40;
    m_searchHint = new EmptyState(QStringLiteral("search"), QString(), QString(), QString(), nullptr, hintOptions);
    showSearchState(QString());
    body->addWidget(m_searchHint);

    m_resultsHost = new SolidContent(theme::APP_BG);
    m_resultsHost->setObjectName(QStringLiteral("DashContent"));
    m_resultsBox = new QVBoxLayout(m_resultsHost);
    m_resultsBox->setContentsMargins(0, 2, 6, 8);
    m_resultsBox->setSpacing(4);
    m_resultsScroll = pageScroll(new QScrollArea);
    m_resultsScroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_resultsScroll->setWidget(m_resultsHost);
    m_resultsScroll->hide();
    body->addWidget(m_resultsScroll, 1);
    body->addStretch(0);
    // Channel logos for the rows on screen only, after layout or a scroll.
    m_searchLogoTimer = new QTimer(this);
    m_searchLogoTimer->setSingleShot(true);
    m_searchLogoTimer->setInterval(80);
    connect(m_searchLogoTimer, &QTimer::timeout, this, &HomePage::requestSearchLogos);
    connect(m_resultsScroll->verticalScrollBar(), &QScrollBar::valueChanged, this, [this] { m_searchLogoTimer->start(); });
    return page;
}

void HomePage::onSearchText(const QString &text)
{
    if (!text.trimmed().isEmpty()) {
        m_searchTimer->start();
    } else {
        m_searchTimer->stop();
        runSearch();  // clearing is instant
    }
}

// The search EmptyState: "Find anything" with no query, else the "No matches" variant.
void HomePage::showSearchState(const QString &query)
{
    if (query.isEmpty()) {
        m_searchHint->setContent(QStringLiteral("search"), QStringLiteral("Find anything"),
                                 QStringLiteral("Type a channel, category or playlist name. Use ↑ ↓ to move through results and Enter to open one."));
        return;
    }
    m_searchHint->setContent(QStringLiteral("search"), QStringLiteral("No matches for “%1”").arg(elide(query, 40)),
                             QStringLiteral("Try a shorter name, or a different filter above."));
}

void HomePage::setSearchFilter(const QString &key)
{
    m_searchFilter = key;
    QPushButton *chip = m_filterChips.value(key);
    if (chip && !chip->isChecked())
        chip->setChecked(true);
    m_searchTimer->stop();
    runSearch();
}

void HomePage::refreshSearch()
{
    if (!m_searchInput->text().trimmed().isEmpty()) {
        m_searchTimer->stop();
        runSearch();
    }
}

bool HomePage::eventFilter(QObject *watched, QEvent *event)
{
    if (watched == m_headerTools && event->type() == QEvent::ParentChange && m_headerTools->parentWidget() != this) {
        // The header has adopted the tools: show them if Home is up.
        QTimer::singleShot(0, this, [this] { m_headerTools->setVisible(m_stack->currentIndex() == PAGE_DASH); });
        return false;
    }
    if (watched == m_searchInput && event->type() == QEvent::KeyPress) {
        const int key = static_cast<QKeyEvent *>(event)->key();
        if (key == Qt::Key_Down || key == Qt::Key_Up) {
            if (m_searchTimer->isActive()) {  // the results are stale: flush
                m_searchTimer->stop();
                runSearch();
            }
            moveSearchSel(key == Qt::Key_Down ? 1 : -1);
            return true;
        }
        if (key == Qt::Key_Return || key == Qt::Key_Enter) {
            if (m_searchTimer->isActive()) {
                m_searchTimer->stop();
                runSearch();
            }
            if (m_searchSel >= 0 && m_searchSel < m_searchRows.size() && m_searchRows.at(m_searchSel))
                m_searchRows.at(m_searchSel)->activate();
            return true;
        }
        if (key == Qt::Key_Escape && !m_searchInput->text().isEmpty()) {
            m_searchInput->clear();
            return true;
        }
    }
    return QWidget::eventFilter(watched, event);
}

void HomePage::moveSearchSel(int step)
{
    if (m_searchRows.isEmpty())
        return;
    const int n = static_cast<int>(m_searchRows.size());
    const int index = m_searchSel >= 0 ? m_searchSel + step : 0;
    selectSearchRow(std::max(0, std::min(n - 1, index)));
}

void HomePage::selectSearchRow(int index)
{
    if (m_searchSel >= 0 && m_searchSel < m_searchRows.size() && m_searchRows.at(m_searchSel))
        m_searchRows.at(m_searchSel)->setSelected(false);
    m_searchSel = index;
    if (index >= 0 && index < m_searchRows.size() && m_searchRows.at(index)) {
        SearchRow *row = m_searchRows.at(index);
        row->setSelected(true);
        m_resultsScroll->ensureWidgetVisible(row, 0, 40);
    }
}

void HomePage::onSearchRowFocused(SearchRow *row)
{
    for (qsizetype i = 0; i < m_searchRows.size(); ++i)
        if (m_searchRows.at(i) == row) {
            selectSearchRow(static_cast<int>(i));
            return;
        }
}

// The lowercase cleaned names and results for kind, built once per source list: each keystroke is then a plain substring test.
const QList<HomePage::SearchKey> &HomePage::searchPool(const QString &kind)
{
    QString source;
    if (kind == QLatin1String("channel"))
        // The categories count too: they name the channels' categories.
        source = (!m_searchIndex.isEmpty() ? QStringLiteral("index:%1").arg(m_searchSrcVersion.value(QStringLiteral("index")))
                                           : QStringLiteral("fallback:%1").arg(m_searchSrcVersion.value(QStringLiteral("fallback"))))
                 + QStringLiteral("|categories:%1").arg(m_searchSrcVersion.value(QStringLiteral("categories")));
    else if (kind == QLatin1String("category"))
        source = QStringLiteral("categories:%1").arg(m_searchSrcVersion.value(QStringLiteral("categories")));
    else
        source = QStringLiteral("profiles:%1").arg(m_searchSrcVersion.value(QStringLiteral("profiles")));
    const auto cached = m_searchKeySrc.constFind(kind);
    if (cached != m_searchKeySrc.constEnd() && *cached == source)
        return m_searchKeys[kind];
    QList<SearchKey> keys;
    if (kind == QLatin1String("channel")) {
        const QList<Stream> &src = !m_searchIndex.isEmpty() ? m_searchIndex : m_searchFallback;
        // The index can land before the category names, and the client then keeps the raw id: name it from the categories known now.
        QHash<QString, QString> names;
        for (const Category &category : std::as_const(m_searchCategories))
            names.insert(category.id, category.name);
        QSet<qint64> seen;
        for (const Stream &stream : src) {
            if (seen.contains(stream.id))
                continue;
            seen.insert(stream.id);
            SearchHit hit;
            hit.kind = kind;
            hit.stream = stream;
            if (!stream.categoryId.isEmpty() && (stream.category.isEmpty() || stream.category == stream.categoryId))
                hit.stream.category = names.value(stream.categoryId);
            keys.append({textfmt::cleanName(stream.name).toLower(), hit});
        }
    } else if (kind == QLatin1String("category")) {
        for (const Category &category : std::as_const(m_searchCategories)) {
            SearchHit hit;
            hit.kind = kind;
            hit.category = category;
            keys.append({textfmt::cleanName(category.name).toLower(), hit});
        }
    } else {
        for (const config::Profile &profile : std::as_const(m_profiles)) {
            SearchHit hit;
            hit.kind = kind;
            hit.profile = profile;
            keys.append({textfmt::cleanName(profile.name).toLower(), hit});
        }
    }
    m_searchKeys.insert(kind, keys);
    m_searchKeySrc.insert(kind, source);
    return m_searchKeys[kind];
}

void HomePage::runSearch()
{
    const QString text = m_searchInput->text();
    const QString query = textfmt::cleanName(text).trimmed().toLower();
    const QString filter = m_searchFilter;
    // A background refresh (categories or the index landing) re-runs the same query: keep the keyboard cursor, Tab focus and scroll on
    // the same result instead of snapping back to the first row.
    std::optional<QString> keepSel;
    std::optional<QString> keepFocus;
    int keepScroll = 0;
    if (m_searchLast == std::make_pair(query, filter)) {
        if (m_searchSel >= 0 && m_searchSel < m_searchRows.size() && m_searchRows.at(m_searchSel))
            keepSel = m_searchRows.at(m_searchSel)->key();
        if (auto *fw = qobject_cast<SearchRow *>(QApplication::focusWidget()))
            if (m_searchRows.contains(QPointer<SearchRow>(fw)))
                keepFocus = fw->key();
        keepScroll = m_resultsScroll->verticalScrollBar()->value();
    }
    m_searchLast = std::make_pair(query, filter);
    m_searchRows.clear();
    m_searchSel = -1;
    m_resultsHost->setUpdatesEnabled(false);
    clearLayout(m_resultsBox);
    m_searchHint->setVisible(query.isEmpty());
    m_resultsScroll->setVisible(!query.isEmpty());
    if (query.isEmpty()) {
        showSearchState(QString());
        m_searchCount->setText(QString());
        m_resultsHost->setUpdatesEnabled(true);
        return;
    }

    static const QRegularExpression whitespace(QStringLiteral("\\s+"), QRegularExpression::UseUnicodePropertiesOption);
    const QStringList terms = query.split(whitespace, Qt::SkipEmptyParts);
    const int cap = filter == QLatin1String("all") ? SEARCH_GROUP_CAP : SEARCH_FULL_CAP;
    struct Group {
        QString label;
        QString kind;
        QList<SearchHit> items;
        int total;
    };
    QList<Group> groups;
    int totalAll = 0;
    const QList<std::pair<QString, QString>> &filters = searchFilters();
    for (qsizetype g = 1; g < filters.size(); ++g) {
        const auto &[label, kind] = filters.at(g);
        if (filter != QLatin1String("all") && filter != kind)
            continue;
        QList<SearchHit> prefix;
        QList<SearchHit> rest;
        int total = 0;
        for (const SearchKey &entry : searchPool(kind)) {
            if (std::all_of(terms.begin(), terms.end(), [&entry](const QString &t) { return entry.key.contains(t); })) {
                ++total;
                // Names that start with the query rank first.
                if (entry.key.startsWith(query)) {
                    if (prefix.size() < cap)
                        prefix.append(entry.hit);
                } else if (rest.size() < cap) {
                    rest.append(entry.hit);
                }
            }
        }
        if (total) {
            QList<SearchHit> items = prefix + rest;
            if (items.size() > cap)
                items.resize(cap);
            groups.append({label, kind, items, total});
            totalAll += total;
        }
    }

    m_searchCount->setText(totalAll ? QStringLiteral("%1 result%2").arg(commas(totalAll), totalAll != 1 ? QStringLiteral("s") : QString()) : QString());
    if (groups.isEmpty()) {
        // The same EmptyState as "Find anything", not a second design.
        showSearchState(text.trimmed());
        m_resultsScroll->hide();
        m_searchHint->show();
        m_resultsHost->setUpdatesEnabled(true);
        return;
    }
    for (const Group &group : std::as_const(groups)) {
        m_resultsBox->addWidget(searchGroupHeader(group.label, group.kind, static_cast<int>(group.items.size()), group.total, filter));
        for (const SearchHit &hit : group.items) {
            auto *row = new SearchRow(hit, m_searchRows.isEmpty());
            connect(row, &SearchRow::clicked, this, &HomePage::onSearchRow);
            connect(row, &SearchRow::focused, this, &HomePage::onSearchRowFocused);
            m_resultsBox->addWidget(row);
            m_searchRows.append(row);
        }
        if (filter != QLatin1String("all") && group.total > group.items.size()) {
            auto *more = new QLabel(QStringLiteral("Showing the first %1 of %2 — keep typing to narrow it down").arg(group.items.size()).arg(commas(group.total)));
            more->setObjectName(QStringLiteral("SearchMore"));
            m_resultsBox->addWidget(more);
        }
    }
    m_searchSel = m_searchRows.isEmpty() ? -1 : 0;
    m_resultsBox->addStretch(1);
    m_resultsHost->setUpdatesEnabled(true);
    QStringList keys;
    for (const QPointer<SearchRow> &row : std::as_const(m_searchRows))
        keys.append(row->key());
    QScrollBar *bar = m_resultsScroll->verticalScrollBar();
    if (keepSel && keys.contains(*keepSel)) {
        m_searchRows.at(m_searchSel)->setSelected(false);
        m_searchSel = static_cast<int>(keys.indexOf(*keepSel));
        SearchRow *row = m_searchRows.at(m_searchSel);
        row->setSelected(true);
        // The new rows aren't laid out yet: the scroll range is stale.
        QTimer::singleShot(0, this, [this, row = QPointer<SearchRow>(row), keepScroll] { restoreSearchScroll(row, keepScroll); });
    }
    bar->setValue(0);
    if (keepFocus && keys.contains(*keepFocus))
        m_searchRows.at(keys.indexOf(*keepFocus))->setFocus(Qt::OtherFocusReason);
    m_searchLogoTimer->start();  // once the new rows are laid out
}

// Real logos for the channel rows inside the results viewport: cached ones land now, the rest are fetched and land via rowLogoArrived.
void HomePage::requestSearchLogos()
{
    if (!m_rowLogoLookup || !m_rowLogoRequest || m_resultsScroll->isHidden())
        return;
    const int top = m_resultsScroll->verticalScrollBar()->value();
    const int bottom = top + m_resultsScroll->viewport()->height();
    for (const QPointer<SearchRow> &row : std::as_const(m_searchRows)) {
        if (!row || row->logoUrl.isEmpty())
            continue;
        const int y = row->y();
        if (y > bottom)
            break;  // rows are in layout order
        if (y + row->height() < top)
            continue;
        const QPixmap pix = m_rowLogoLookup(row->logoUrl);
        if (!pix.isNull())
            row->setLogo(pix);
        else
            m_rowLogoRequest(row->logoUrl);
    }
}

void HomePage::restoreSearchScroll(QPointer<SearchRow> row, int value)
{
    if (row && m_searchRows.contains(row)) {
        m_resultsScroll->verticalScrollBar()->setValue(value);
        m_resultsScroll->ensureWidgetVisible(row, 0, 40);
    }
}

// "Channels · 12 of 340", 34 px above its rows' block and 10 under it, and a white "Show all" key that switches the filter chip to
// this group when the All view is capped.
QWidget *HomePage::searchGroupHeader(const QString &label, const QString &kind, int shown, int total, const QString &filter)
{
    auto *host = new QWidget;
    auto *row = new QHBoxLayout(host);
    row->setContentsMargins(0, 34 - 4, 0, 10 - 4);  // less the results' own 4 px spacing
    row->setSpacing(8);
    auto *header = new QLabel(QStringLiteral("%1 · %2 of %3").arg(label, commas(shown), commas(total)));
    header->setObjectName(QStringLiteral("SearchGroup"));
    header->setFont(theme::font(15, 700, 100, true));
    row->addWidget(header, 0, Qt::AlignVCenter);
    row->addStretch(1);
    if (filter == QLatin1String("all") && total > shown) {
        auto *link = new ambient::FaceButton(QStringLiteral("chevron"), QStringLiteral("Show all"), 36);
        link->setObjectName(QStringLiteral("SearchShowAll"));
        link->setTextPx(13);
        link->setGlyph(18);
        link->setIconTrailing(true);
        link->setToolTip(QStringLiteral("Show every matching %1 result").arg(label.toLower()));
        connect(link, &QAbstractButton::clicked, this, [this, kind] { setSearchFilter(kind); });
        row->addWidget(link, 0, Qt::AlignVCenter);
    }
    return host;
}

void HomePage::onSearchRow(const SearchHit &hit)
{
    if (hit.kind == QLatin1String("channel"))
        emit channelChosen(hit.stream);
    else if (hit.kind == QLatin1String("playlist"))
        emit profileChosen(hit.profile);
    else if (hit.kind == QLatin1String("category"))
        emit categoryOpened(hit.category);
}

void HomePage::setSearchCategories(const QList<Category> &categories)
{
    m_searchCategories = categories;
    bumpSearchSource(QStringLiteral("categories"));
    if (m_stack->currentIndex() == PAGE_SEARCH)
        refreshSearch();
}

void HomePage::bumpSearchSource(const QString &source)
{
    m_searchSrcVersion[source] += 1;
}

// ----------------------------------------------------------------------------- the settings --- //
QWidget *HomePage::buildSettingsPage()
{
    QScrollArea *scroll = pageScroll(new QScrollArea);
    m_settingsScroll = scroll;
    trackScroll(scroll, PAGE_SETTINGS);
    auto *content = new SolidContent(theme::APP_BG);
    content->setObjectName(QStringLiteral("DashContent"));
    // The design's column: 960 px on the page keyline, the sections' headings in its first 220. The right margin is RING px narrower so
    // a face's halo room overhangs it and the face itself lines up with the hairlines. The content spans the viewport, so the room it
    // paints scrolls as one piece.
    constexpr int ring = ambient::FaceButton::RING;
    auto *outer = new QHBoxLayout(content);
    outer->setContentsMargins(0, 0, 0, 0);
    outer->setSpacing(0);
    auto *column = new QWidget;
    column->setMaximumWidth(theme::PAGE_MEASURE + 2 * theme::PAGE_GUTTER);
    outer->addWidget(column, 1);
    outer->addStretch(0);
    auto *body = new QVBoxLayout(column);
    body->setContentsMargins(theme::PAGE_GUTTER, theme::PAGE_TOP + 11, theme::PAGE_GUTTER - ring, 72);
    body->setSpacing(0);
    QWidget *header = pageHeader(QStringLiteral("Settings"));
    body->addWidget(header);
    const auto *title = static_cast<const home::FitTitle *>(header->findChild<QWidget *>(QStringLiteral("PageTitle")));
    body->addSpacing(std::max(0, 28 - (title ? title->overhang() : 0)));

    // Account: the playlist's letter, its name and state, when it expires, and its two keys.
    auto *acc = new QWidget;
    auto *accl = new QHBoxLayout(acc);
    accl->setContentsMargins(0, 0, 0, 0);
    accl->setSpacing(0);
    m_accAvatar = new QLabel;
    m_accAvatar->setFixedSize(72, 72);
    m_accAvatar->setProperty("letterName", QStringLiteral("?"));
    const auto paintAvatar = [this] {
        m_accAvatar->setPixmap(ambient::avatar(m_accAvatar->property("letterName").toString(), 72, m_accAvatar->devicePixelRatioF(), true));
    };
    paintAvatar();
    connect(&ambient::room(), &ambient::Room::changed, m_accAvatar, paintAvatar);
    auto *accInfo = new QVBoxLayout;
    accInfo->setSpacing(8);
    auto *accTop = new QHBoxLayout;
    accTop->setSpacing(14);
    m_accName = new QLabel(QStringLiteral("—"));
    m_accName->setObjectName(QStringLiteral("SettingsAccountName"));
    m_accName->setFont(theme::font(30, 700, 80));
    // The state: a 7 px dot and a word, green when active.
    m_accPill = new QFrame;
    m_accPill->setObjectName(QStringLiteral("AccountBadge"));
    auto *apRow = new QHBoxLayout(m_accPill);
    apRow->setContentsMargins(0, 0, 0, 0);
    apRow->setSpacing(7);
    m_accPillDot = new QLabel;
    m_accPillDot->setFixedSize(7, 7);
    m_accPillDot->setObjectName(QStringLiteral("AccountBadgeDot"));
    m_accPillText = new QLabel(QStringLiteral("Active"));
    m_accPillText->setObjectName(QStringLiteral("AccountBadgeText"));
    m_accPillText->setFont(theme::font(14, 700));
    apRow->addWidget(m_accPillDot, 0, Qt::AlignVCenter);
    apRow->addWidget(m_accPillText, 0, Qt::AlignVCenter);
    accTop->addWidget(m_accName);
    accTop->addWidget(m_accPill, 0, Qt::AlignVCenter);
    accTop->addStretch(1);
    m_accMeta = new MetaFlow;
    accInfo->addStretch(1);
    accInfo->addLayout(accTop);
    accInfo->addWidget(m_accMeta);
    accInfo->addStretch(1);
    auto *bAccInfo = new ambient::FaceButton(QStringLiteral("account"), QStringLiteral("Account info"), 44);
    bAccInfo->setGlyph(18);
    bAccInfo->setObjectName(QStringLiteral("AccountInfoKey"));
    connect(bAccInfo, &QAbstractButton::clicked, this, &HomePage::accountRequested);
    auto *bAccEdit = new ambient::FaceButton(QStringLiteral("edit"), QStringLiteral("Edit"), 44);
    bAccEdit->setGlyph(18);
    bAccEdit->setObjectName(QStringLiteral("AccountEditKey"));
    connect(bAccEdit, &QAbstractButton::clicked, this, &HomePage::emitEditActive);
    accl->addWidget(m_accAvatar, 0, Qt::AlignVCenter);
    accl->addSpacing(22);
    accl->addLayout(accInfo, 1);
    accl->addSpacing(22 - ring);
    accl->addWidget(bAccInfo, 0, Qt::AlignVCenter);
    accl->addSpacing(22 - 2 * ring);
    accl->addWidget(bAccEdit, 0, Qt::AlignVCenter);
    body->addWidget(settingsSection(QStringLiteral("Account"), acc));

    // Playback.
    auto *play = new QWidget;
    auto *pc = new QVBoxLayout(play);
    pc->setContentsMargins(0, 0, 0, 0);
    pc->setSpacing(0);
    m_chkHls = new ToggleSwitch;
    connect(m_chkHls, &ToggleSwitch::toggled, this, [this](bool on) { emit formatChanged(on ? QStringLiteral("m3u8") : QStringLiteral("ts")); });
    pc->addWidget(settingsRow(QStringLiteral("Prefer HLS (.m3u8)"), QStringLiteral("Switch on if a channel won't play"), m_chkHls, 0));
    m_chkLowLat = new ToggleSwitch;
    connect(m_chkLowLat, &ToggleSwitch::toggled, this, &HomePage::lowLatencyChanged);
    pc->addWidget(settingsRow(QStringLiteral("Low latency"), QStringLiteral("Closer to live; may stutter"), m_chkLowLat, 0));
    // The decoder in use: a 36 px outlined pill, a dot and its name.
    m_decPill = new QFrame;
    m_decPill->setObjectName(QStringLiteral("DecoderPill"));
    m_decPill->setFixedHeight(36);
    auto *dpRow = new QHBoxLayout(m_decPill);
    dpRow->setContentsMargins(15, 0, 15, 0);
    dpRow->setSpacing(8);
    m_decIcon = new QLabel;
    m_decIcon->setObjectName(QStringLiteral("DecoderPillDot"));
    m_decIcon->setFixedSize(7, 7);
    dpRow->addWidget(m_decIcon, 0, Qt::AlignVCenter);
    m_decText = new QLabel(QString());
    m_decText->setObjectName(QStringLiteral("DecoderPillText"));
    m_decText->setFont(theme::font(14, 600));
    dpRow->addWidget(m_decText, 0, Qt::AlignVCenter);
    QFrame *decRow = settingsRow(QStringLiteral("Hardware decoding"), QStringLiteral("Uses the GPU when the stream allows it"), m_decPill);
    m_decHint = decRow->findChild<QLabel *>(QStringLiteral("SettingsRowHint"));
    pc->addWidget(decRow);
    setDecoder(QString(), false);
    body->addWidget(settingsSection(QStringLiteral("Playback"), play));

    // Appearance: the accent presets, never the reserved LIVE, OK or GOLD signal colours.
    auto *accentWrap = new QWidget;
    auto *accentRow = new QHBoxLayout(accentWrap);
    accentRow->setContentsMargins(0, 0, 0, 0);
    accentRow->setSpacing(14 - 10);
    m_accentGroup = new QButtonGroup(this);
    m_accentGroup->setExclusive(true);
    for (const theme::AccentPreset &preset : theme::accentPresets()) {
        const QString key = QString::fromLatin1(preset.key);
        const QString label = QString::fromUtf8(preset.label);
        auto *sw = new AccentSwatch(QString::fromLatin1(preset.accent));
        sw->setObjectName(QStringLiteral("AccentSwatch"));
        sw->setProperty("tone", key);
        sw->setToolTip(label);
        sw->setAccessibleName(label + QStringLiteral(" accent"));
        connect(sw, &QAbstractButton::clicked, this, [this, key] { onAccentClicked(key); });
        m_accentGroup->addButton(sw);
        accentRow->addWidget(sw);
        m_accentSwatches.insert(key, sw);
    }
    m_accentLabel = new QLabel(QString());
    m_accentLabel->setObjectName(QStringLiteral("AccentName"));
    m_accentLabel->setFont(theme::font(15, 600));
    accentRow->addSpacing(22 - ring - accentRow->spacing());  // 14 px gap and 8 px margin
    accentRow->addWidget(m_accentLabel, 0, Qt::AlignVCenter);
    setAccent(theme::ACCENT_KEY);
    auto *appr = new QWidget;
    auto *apc = new QVBoxLayout(appr);
    apc->setContentsMargins(0, 0, 0, 0);
    apc->setSpacing(0);
    apc->addWidget(settingsRow(QStringLiteral("Accent colour"), QStringLiteral("Some colours update fully after a restart."), accentWrap));
    body->addWidget(settingsSection(QStringLiteral("Appearance"), appr));

    // App: three actions. "Account info" lives with the account above: one entry point, not the same dialog twice.
    auto *app = new QWidget;
    auto *ac = new QVBoxLayout(app);
    ac->setContentsMargins(0, 0, ring, 0);
    ac->setSpacing(0);
    auto *bUpd = new SettingsAction(QStringLiteral("update"), QStringLiteral("Check for updates"));
    connect(bUpd, &QAbstractButton::clicked, this, &HomePage::checkUpdatesRequested);
    auto *bKeys = new SettingsAction(QStringLiteral("hotkeys"), QStringLiteral("Hotkeys"));
    connect(bKeys, &QAbstractButton::clicked, this, &HomePage::hotkeysRequested);
    auto *bAdd = new SettingsAction(QStringLiteral("add"), QStringLiteral("Add a playlist"));
    connect(bAdd, &QAbstractButton::clicked, this, &HomePage::addProfileRequested);
    ac->addWidget(bUpd);
    ac->addWidget(bKeys);
    ac->addWidget(bAdd);
    body->addWidget(settingsSection(QStringLiteral("App"), app));

    // Danger zone: one row, its key in red.
    auto *removeKey = new ambient::FaceButton(QStringLiteral("delete"), QStringLiteral("Remove"), 44);
    removeKey->setGlyph(18);
    removeKey->setDanger(true);
    removeKey->setObjectName(QStringLiteral("RemoveProfileKey"));
    m_btnRemove = removeKey;
    connect(m_btnRemove, &QAbstractButton::clicked, this, &HomePage::removeProfileRequested);
    auto *danger = new QWidget;
    auto *dc = new QVBoxLayout(danger);
    dc->setContentsMargins(0, 0, 0, 0);
    dc->setSpacing(0);
    dc->addWidget(settingsRow(QStringLiteral("Remove current profile"), QStringLiteral("Deletes its favorites and history from this PC"), removeKey, 0));
    body->addWidget(settingsSection(QStringLiteral("Danger zone"), danger));

    body->addStretch(1);
    scroll->setWidget(content);
    return scroll;
}

// ---------------------------------------------------------------------------- the public API --- //
void HomePage::setProfiles(const QList<config::Profile> &profiles, const QString &activeName)
{
    m_profiles = profiles;
    m_activeName = activeName;
    bumpSearchSource(QStringLiteral("profiles"));
    QString key = activeName;
    for (const config::Profile &p : profiles)
        key += QChar(0x1e) + p.name + QChar(0x1f) + p.host;
    if (m_built.value(QStringLiteral("profiles")) == key && m_built.contains(QStringLiteral("profiles"))) {
        rebuildPlaylists();  // its own key: the meta line may differ
        return;
    }
    m_built.insert(QStringLiteral("profiles"), key);
    m_profileName->setText(elide(textfmt::cleanName(activeName).isEmpty() ? QStringLiteral("—") : textfmt::cleanName(activeName), 22));
    if (m_headerTools)
        m_headerTools->refit();
    syncHeaderTools();
    rebuildPlaylists();
    const bool canRemove = m_profiles.size() > 1;
    m_btnRemove->setEnabled(canRemove);
    m_btnRemove->setToolTip(canRemove ? QString() : QStringLiteral("Add another playlist before removing this one"));
}

void HomePage::setActiveMeta(std::optional<int> categories)
{
    m_activeCategories = categories;
    rebuildPlaylists();
}

void HomePage::emitEditActive()
{
    for (const config::Profile &p : std::as_const(m_profiles))
        if (p.name == m_activeName) {
            emit editProfileRequested(p);
            return;
        }
}

void HomePage::setContinue(const QString &name, const QString &subtitle, std::optional<qint64> number)
{
    // Features channel name in the hero, resetting its logo: a real one arrives via setContinueLogo. The same arguments again (a Home
    // revisit) change nothing: the hero keeps its logo, tone and any EPG line setNowNext put there.
    const QString key = name + QChar(0x1f) + subtitle + QChar(0x1f) + (number ? QString::number(*number) : QString());
    if (m_built.contains(QStringLiteral("hero")) && m_built.value(QStringLiteral("hero")) == key)
        return;
    m_built.insert(QStringLiteral("hero"), key);
    bumpGen(QStringLiteral("hero"));
    m_featuredName = name;
    if (!name.isEmpty()) {
        m_hero->setFeatured(name, QPixmap(), number ? QStringLiteral("Channel %1").arg(*number) : textfmt::cleanName(subtitle));
        // The programme line falls back to the category (EPG overrides via setNowNext); the 4K/HD chip carries the quality and the LIVE
        // pill says live: never a second "Live now" line.
        QString program = textfmt::cleanName(subtitle);
        if (program.trimmed().toLower() == QLatin1String("live now"))
            program.clear();
        m_hero->setProgram(program, QString(), std::nullopt);
    } else {
        m_hero->setFeatured(std::nullopt, QPixmap());
        m_hero->setProgram(QStringLiteral("Pick a channel from Live TV to get started"), QStringLiteral("Your recent channels and favourites will show up here."),
                           std::nullopt);
    }
}

void HomePage::setContinueLogo(const QString &url)
{
    if (!url.isEmpty())
        requestLogo(url, m_hero, [hero = QPointer<SpotlightHero>(m_hero)](const QPixmap &pm) {
            if (hero)
                hero->setLogo(pm);
        }, QStringLiteral("hero"));
}

void HomePage::setNowNext(const QString &now, const QString &next, double fraction, std::optional<qint64> start, std::optional<qint64> end)
{
    // The hero's programme and sub lines and progress, from best-effort EPG; ignored in the empty welcome state.
    if (!m_hero->hasContent())
        return;
    if (!now.isEmpty()) {
        const QString sub = !next.isEmpty() ? QStringLiteral("Up next · ") + textfmt::cleanName(next) : QString();
        m_hero->setProgram(textfmt::cleanName(now), sub, fraction, start, end);
    } else if (!next.isEmpty()) {
        m_hero->setProgram(QStringLiteral("Up next · ") + textfmt::cleanName(next), QString(), std::nullopt);
    }
}

// The "From {category}" carousel: the first channels of the list the Live TV page shows. Honest copy, not a "trending" claim. No items
// hides the shelf.
void HomePage::setTrending(const QString &category, const QList<Stream> &items)
{
    const QString label = fromLabel(category);
    QList<std::pair<Stream, QString>> rows;
    QString key = label;
    for (const Stream &s : items) {
        rows.append({s, numberMeta(s)});
        key += QChar(0x1e) + itemIdent(s);
    }
    if (m_built.contains(QStringLiteral("trend")) && m_built.value(QStringLiteral("trend")) == key) {
        for (qsizetype i = 0; i < std::min(m_trendCards.size(), rows.size()); ++i)
            if (m_trendCards.at(i))
                updateCard(m_trendCards.at(i), rows.at(i).first, rows.at(i).second);
        retryLogos(m_trendCards, QStringLiteral("trend"));
        return;
    }
    m_built.insert(QStringLiteral("trend"), key);
    m_trendSection->setText(label);
    m_trendBlock->setVisible(!items.isEmpty());
    m_trendCards = refillStrip(m_trendStrip, m_trendCards, rows, QStringLiteral("trend"));
    retabDashboard();
}

// The "Continue watching" row: live channels and their "when" labels; a tile emits channelChosen. The same items again only refresh each
// tile's "when" line in place.
void HomePage::setRecent(const QList<std::pair<Stream, QString>> &items)
{
    m_recent = items;
    QString key;
    for (const auto &[item, when] : items)
        key += QChar(0x1e) + itemIdent(item);
    if (m_built.contains(QStringLiteral("recent")) && m_built.value(QStringLiteral("recent")) == key) {
        for (qsizetype i = 0; i < std::min(m_recentCards.size(), items.size()); ++i)
            if (m_recentCards.at(i))
                updateCard(m_recentCards.at(i), items.at(i).first, items.at(i).second);
        retryLogos(m_recentCards, QStringLiteral("recent"));
    } else {
        // A play prepends one item: only that tile is built, the rest are reused and re-ordered.
        m_built.insert(QStringLiteral("recent"), key);
        m_recentBlock->setVisible(!items.isEmpty());
        m_recentCards = refillStrip(m_recentStrip, m_recentCards, items, QStringLiteral("recent"));
        retabDashboard();
    }
    m_searchFallback = m_favorites;
    for (const auto &[s, when] : std::as_const(m_recent))
        if (s.kind == QLatin1String("live"))
            m_searchFallback.append(s);
    bumpSearchSource(QStringLiteral("fallback"));
}

void HomePage::setFavorites(const QList<Stream> &streams)
{
    m_favorites = streams;
    QList<std::pair<Stream, QString>> rows;
    QString key;
    for (const Stream &s : streams) {
        rows.append({s, numberMeta(s)});
        key += QChar(0x1e) + itemIdent(s);
    }
    if (m_built.contains(QStringLiteral("fav")) && m_built.value(QStringLiteral("fav")) == key) {
        for (const QList<QPointer<TileCard>> *cards : {&m_favCards, &m_favTiles})
            for (qsizetype i = 0; i < std::min(cards->size(), rows.size()); ++i)
                if (cards->at(i))
                    updateCard(cards->at(i), rows.at(i).first, rows.at(i).second);
        retryLogos(m_favCards, QStringLiteral("fav"));
        retryLogos(m_favTiles, QStringLiteral("favpage"));
    } else {
        m_built.insert(QStringLiteral("fav"), key);
        // The dashboard row.
        m_favRow->setVisible(!streams.isEmpty());
        m_favEmpty->setVisible(streams.isEmpty());
        m_favCards = refillStrip(m_favStrip, m_favCards, rows, QStringLiteral("fav"));
        // The Favorites page's grid, reflowed to the viewport width, in its own logo section so the row's requests are never voided.
        auto [tiles, gone] = reuseCards(m_favTiles, rows, QStringLiteral("favpage"));
        parkFocus(m_favGrid->parentWidget(), &gone);
        for (TileCard *tile : std::as_const(gone)) {
            tile->setParent(nullptr);
            tile->deleteLater();
        }
        m_favTiles.clear();
        for (TileCard *tile : std::as_const(tiles))
            m_favTiles.append(tile);
        m_favPageEmpty->setVisible(streams.isEmpty());
        const qsizetype n = streams.size();
        m_favPageSub->setText(n ? QStringLiteral("%1 channel%2 · Enter or click to watch").arg(n).arg(n != 1 ? QStringLiteral("s") : QString())
                                : QStringLiteral("Channels you star show up here"));
        relayoutFavorites(true);
        retabDashboard();
    }
    // A small fallback search pool until the full index loads.
    m_searchFallback = streams;
    for (const auto &[s, when] : std::as_const(m_recent))
        if (s.kind == QLatin1String("live"))
            m_searchFallback.append(s);
    bumpSearchSource(QStringLiteral("fallback"));
}

void HomePage::setSearchIndex(const QList<Stream> &streams)
{
    // The host re-sends the same list on every Home visit; only a new list voids the precomputed search keys.
    if (m_hasSearchIndexSrc && streams.constData() == m_searchIndexSrc.constData() && streams.size() == m_searchIndexSrc.size())
        return;
    m_hasSearchIndexSrc = true;
    m_searchIndexSrc = streams;
    m_searchIndex = streams;
    bumpSearchSource(QStringLiteral("index"));
    if (m_stack->currentIndex() == PAGE_SEARCH)
        refreshSearch();  // the index arrived while a query was showing
}

void HomePage::setFormat(const QString &format)
{
    m_chkHls->blockSignals(true);
    m_chkHls->setChecked(format == QLatin1String("m3u8"));
    m_chkHls->blockSignals(false);
}

void HomePage::setLowLatency(bool on)
{
    m_chkLowLat->blockSignals(true);
    m_chkLowLat->setChecked(on);
    m_chkLowLat->blockSignals(false);
}

void HomePage::setAccent(const QString &key)
{
    // Reflects the active accent preset in Settings, without a signal.
    QAbstractButton *sw = m_accentSwatches.value(key);
    if (sw && !sw->isChecked())
        sw->setChecked(true);
    QString label;
    for (const theme::AccentPreset &preset : theme::accentPresets())
        if (key == QLatin1String(preset.key))
            label = QString::fromUtf8(preset.label);
    m_accentLabel->setText(label);
}

void HomePage::onAccentClicked(const QString &key)
{
    setAccent(key);
    emit accentChanged(key);
}

// Settings' decoder pill. Empty or "—" text: nothing decoded yet, a neutral "Idle" chip, never a bare dash.
void HomePage::setDecoder(const QString &text, bool hardware)
{
    const QString key = text + QChar(0x1f) + (hardware ? QLatin1Char('1') : QLatin1Char('0'));
    if (m_built.contains(QStringLiteral("decoder")) && m_built.value(QStringLiteral("decoder")) == key)
        return;  // pushed on every Home visit: skip the re-polish
    m_built.insert(QStringLiteral("decoder"), key);
    const QString trimmed = text.trimmed();
    const bool idle = text.isEmpty() || trimmed == QStringLiteral("—") || trimmed == QLatin1String("-") || trimmed == QLatin1String("?");
    const QString state = idle ? QStringLiteral("idle") : (hardware ? QStringLiteral("hw") : QStringLiteral("sw"));
    m_decText->setText(idle ? QStringLiteral("Idle") : text);
    if (m_decHint) {
        if (state == QLatin1String("hw"))
            m_decHint->setText(QStringLiteral("GPU accelerated"));
        else if (state == QLatin1String("sw"))
            m_decHint->setText(QStringLiteral("Decoding on the CPU — the GPU path isn't available"));
        else
            m_decHint->setText(QStringLiteral("Shows the active decoder while something plays"));
    }
    // hw and state live on the pill and the text: a descendant rule keyed on the parent's property never re-resolves for the child.
    for (QWidget *w : {static_cast<QWidget *>(m_decPill), static_cast<QWidget *>(m_decIcon), static_cast<QWidget *>(m_decText)}) {
        w->setProperty("hw", state == QLatin1String("hw"));
        w->setProperty("state", state);
    }
    repolish({m_decPill, m_decIcon, m_decText});
}

void HomePage::setAccount(const QString &name, const QString &status, const QString &expires, const QString &active, const QString &max, std::optional<int> daysLeft)
{
    const QString days = daysLeft ? QString::number(std::max(0, *daysLeft)) : QString();
    const QString key = QStringList{name, status, expires, active, max, daysLeft ? QString::number(*daysLeft) : QString()}.join(QChar(0x1f));
    if (m_built.contains(QStringLiteral("account")) && m_built.value(QStringLiteral("account")) == key)
        return;  // pushed on every Home visit
    m_built.insert(QStringLiteral("account"), key);
    m_accName->setText(name.isEmpty() ? QStringLiteral("—") : textfmt::cleanName(name));
    m_accAvatar->setProperty("letterName", name.isEmpty() ? QStringLiteral("?") : name);
    m_accAvatar->setPixmap(ambient::avatar(m_accAvatar->property("letterName").toString(), 72, m_accAvatar->devicePixelRatioF(), true));
    const QString statusText = status.trimmed();
    const bool isActive = statusText.toLower() == QLatin1String("active");
    m_accPill->setVisible(!statusText.isEmpty());
    m_accPillText->setText(statusText.isEmpty() ? statusText : statusText.left(1).toUpper() + statusText.mid(1));
    // OK green is reserved for a genuinely active account.
    for (QWidget *w : {static_cast<QWidget *>(m_accPill), static_cast<QWidget *>(m_accPillText), static_cast<QWidget *>(m_accPillDot)})
        w->setProperty("ok", isActive);
    repolish({m_accPill, m_accPillText, m_accPillDot});
    auto *meta = static_cast<MetaFlow *>(m_accMeta);
    meta->clear();
    if (!expires.isEmpty())
        meta->add(metaPair(QStringLiteral("Expires"), expires));
    // Gold within three weeks, red once it has ended.
    if (daysLeft)
        meta->add(metaPair(QStringLiteral("Days left"), days, *daysLeft < 0 ? QStringLiteral("bad") : *daysLeft <= expiry::WARN_DAYS ? QStringLiteral("warn") : QString()));
    if (const std::optional<QString> conn = formatConnections(active, max))
        meta->add(metaPair(QStringLiteral("Connections"), *conn));
}

// ------------------------------------------------------------------------------ the playlists --- //
void HomePage::rebuildPlaylists()
{
    if (!m_playlistStrip)
        return;
    QString key;
    for (const config::Profile &p : std::as_const(m_profiles)) {
        const bool isActive = p.name == m_activeName;
        key += QChar(0x1e) + p.name + QChar(0x1f) + (isActive ? QLatin1Char('1') : QLatin1Char('0')) + QChar(0x1f) + playlistMeta(p, isActive);
    }
    if (m_built.contains(QStringLiteral("playlists")) && m_built.value(QStringLiteral("playlists")) == key)
        return;
    m_built.insert(QStringLiteral("playlists"), key);
    clearLayout(m_playlistStrip);
    m_playlistCards.clear();
    for (const config::Profile &p : std::as_const(m_profiles))
        m_playlistCards.append(makePlaylistCard(p));
    m_playlistCards.append(makeAddCard());
    for (const QPointer<QWidget> &card : std::as_const(m_playlistCards))
        m_playlistStrip->addWidget(card);
    m_playlistStrip->addStretch(1);
    retabDashboard();
}

QString HomePage::playlistMeta(const config::Profile &profile, bool isActive) const
{
    if (isActive) {
        QStringList bits;
        if (!m_searchIndex.isEmpty())
            bits << QStringLiteral("%1 ch").arg(m_searchIndex.size());
        if (m_activeCategories)
            bits << QStringLiteral("%1 cats").arg(*m_activeCategories);
        if (!bits.isEmpty())
            return bits.join(QStringLiteral(" · "));
    }
    return hostLabel(profile.host);
}

QWidget *HomePage::makePlaylistCard(const config::Profile &profile)
{
    const bool isActive = profile.name == m_activeName;
    auto *card = new home::PlaylistCard(profile.name, playlistMeta(profile, isActive), isActive);
    card->setProperty("active", isActive);
    connect(card, &Clickable::clicked, this, [this, profile] { emit profileChosen(profile); });
    // Right-click: edit or delete without having to open the playlist, since one that can't sign in could otherwise never be removed.
    card->setToolTip(QStringLiteral("Right-click to edit or delete"));
    card->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(card, &QWidget::customContextMenuRequested, this, [this, profile, card](const QPoint &pos) { openPlaylistMenu(profile, card->mapToGlobal(pos)); });
    return card;
}

void HomePage::openPlaylistMenu(const config::Profile &profile, const QPoint &globalPos)
{
    QMenu menu(this);
    menu.setMinimumWidth(230);
    addHeader(&menu, profile.name, hostLabel(profile.host));
    if (profile.name != m_activeName) {
        QAction *open = menu.addAction(ambient::qicon(QStringLiteral("play"), 18), QStringLiteral("Open"));
        connect(open, &QAction::triggered, this, [this, profile] { emit profileChosen(profile); });
    }
    QAction *edit = menu.addAction(ambient::qicon(QStringLiteral("edit"), 18), QStringLiteral("Edit account info"));
    connect(edit, &QAction::triggered, this, [this, profile] { emit editProfileRequested(profile); });
    menu.addSeparator();
    QAction *del = menu.addAction(ambient::qicon(QStringLiteral("delete"), 18, QColor(0xFF, 0x6B, 0x7C)), QStringLiteral("Delete playlist"));
    del->setProperty("danger", true);  // a red row
    connect(del, &QAction::triggered, this, [this, profile] { emit deleteProfileRequested(profile); });
    execMenu(menu, globalPos);
}

QWidget *HomePage::makeAddCard()
{
    auto *add = new ambient::FaceButton(QStringLiteral("add"), QStringLiteral("Add playlist"), 48);
    add->setObjectName(QStringLiteral("AddPlaylistKey"));
    add->setTextPx(15);
    add->setGlyph(18);
    add->setCursor(Qt::PointingHandCursor);
    add->setToolTip(QStringLiteral("Add a playlist"));
    connect(add, &QAbstractButton::clicked, this, &HomePage::addProfileRequested);
    // In the cards' row, centred on them.
    auto *host = new QWidget;
    auto *lay = new QVBoxLayout(host);
    lay->setContentsMargins(0, 0, 0, 0);
    lay->addWidget(add, 0, Qt::AlignVCenter);
    host->setFocusProxy(add);
    return host;
}

// --------------------------------------------------------------------------- the carousel tiles --- //
// A clickable landscape tile for a live channel. when is the in-tile #TileMeta line ("5m ago").
TileCard *HomePage::makeTile(const Stream &item, const QString &when, const QString &section)
{
    auto *tile = new home::BackdropTile(item.name, tileQuality(item.name), when);
    auto *card = new TileCard(tile);
    card->item = item;
    card->ident = itemIdent(item);
    setTileTip(card, item);
    // Reads card->item at click time: a reused card opens its current item.
    connect(card, &Clickable::clicked, this, [this, card] { emit channelChosen(card->item); });
    card->logoUrl = item.icon;
    if (!card->logoUrl.isEmpty())
        requestLogo(card->logoUrl, tile, [tile = QPointer<home::BackdropTile>(tile)](const QPixmap &pm) {
            if (tile)
                tile->setBackdrop(pm);
        }, section);
    return card;
}

// Points a kept card (an identical tile) at the newest item and refreshes what changes per visit: the #TileMeta line.
void HomePage::updateCard(TileCard *card, const Stream &item, const QString &when)
{
    card->item = item;
    card->tile->setMeta(when);
    setTileTip(card, item);
}

// Cards for rows, reusing each old card whose tile is identical and building only the new ones. Returns the cards in row order and the
// unused old cards, which the caller deletes.
std::pair<QList<TileCard *>, QList<TileCard *>> HomePage::reuseCards(const QList<QPointer<TileCard>> &oldCards, const QList<std::pair<Stream, QString>> &rows,
                                                                     const QString &section)
{
    QHash<QString, QList<TileCard *>> pool;
    QStringList order;  // the pool's buckets in first-seen order, so the leftovers come out as Python's dict does
    for (const QPointer<TileCard> &card : oldCards) {
        if (!card)
            continue;
        if (!pool.contains(card->ident))
            order.append(card->ident);
        pool[card->ident].append(card);
    }
    bumpGen(section);
    QList<TileCard *> cards;
    QList<QPointer<TileCard>> kept;
    for (const auto &[item, when] : rows) {
        QList<TileCard *> &bucket = pool[itemIdent(item)];
        TileCard *card = nullptr;
        if (!bucket.isEmpty()) {
            card = bucket.takeFirst();
            updateCard(card, item, when);
            kept.append(card);
        } else {
            card = makeTile(item, when, section);
        }
        cards.append(card);
    }
    // The bump voided the kept cards' still-pending logo callbacks.
    retryLogos(kept, section);
    QList<TileCard *> gone;
    for (const QString &ident : std::as_const(order))
        gone += pool.value(ident);
    return {cards, gone};
}

// Re-populates a carousel strip for rows, in order: identical tiles are kept and re-ordered, new ones built and the rest deleted, so after
// a play Continue watching builds one tile, not twelve.
QList<QPointer<TileCard>> HomePage::refillStrip(QHBoxLayout *strip, const QList<QPointer<TileCard>> &oldCards, const QList<std::pair<Stream, QString>> &rows,
                                                const QString &section)
{
    auto [cards, gone] = reuseCards(oldCards, rows, section);
    parkFocus(strip->parentWidget(), &gone);
    while (strip->count())
        delete strip->takeAt(0);  // detach only: the kept cards stay children of the strip's host
    for (TileCard *card : std::as_const(gone)) {
        card->setParent(nullptr);
        card->deleteLater();
    }
    QList<QPointer<TileCard>> out;
    for (TileCard *card : std::as_const(cards)) {
        strip->addWidget(card);
        out.append(card);
    }
    strip->addStretch(1);
    return out;
}

void HomePage::setTileTip(TileCard *card, const Stream &item)
{
    const QString tip = textfmt::cleanName(item.name);
    if (card->toolTip() != tip) {
        card->setToolTip(tip);
        card->setAccessibleName(tip);
    }
}

// After a skipped rebuild: re-requests each logo that never landed. The loader answers from its cache at once or joins the fetch still in
// flight, whose own late callback also still lands, so this costs a lookup per tile.
void HomePage::retryLogos(const QList<QPointer<TileCard>> &cards, const QString &section)
{
    for (const QPointer<TileCard> &card : cards) {
        if (card && !card->logoUrl.isEmpty() && !card->tile->hasBackdrop()) {
            home::BackdropTile *tile = card->tile;
            requestLogo(card->logoUrl, tile, [tile = QPointer<home::BackdropTile>(tile)](const QPixmap &pm) {
                if (tile)
                    tile->setBackdrop(pm);
            }, section);
        }
    }
}

// The Tab order is the visual order. Rebuilt tiles are otherwise appended to the end of the focus chain, after the playlists below them:
// hero, then each shelf's See all and its tiles, then the playlists.
void HomePage::retabDashboard()
{
    if (!m_playlistStrip)
        return;
    QList<QWidget *> chain{m_searchPill, m_profileChip, m_hero->watch, m_hero->fav, m_hero->guideBtn};
    const std::pair<SectionHeader *, const QList<QPointer<TileCard>> *> shelves[] = {
        {m_recentSection, &m_recentCards}, {m_favSection, &m_favCards}, {m_trendSection, &m_trendCards}};
    for (const auto &[header, cards] : shelves) {
        if (header->link)
            chain.append(header->link);
        for (const QPointer<TileCard> &card : *cards)
            if (card)
                chain.append(card);
    }
    for (const QPointer<QWidget> &card : std::as_const(m_playlistCards))
        if (card)
            chain.append(card);
    for (qsizetype i = 0; i + 1 < chain.size(); ++i)
        QWidget::setTabOrder(chain.at(i), chain.at(i + 1));
}

void HomePage::bumpGen(const QString &section)
{
    m_logoGen[section] += 1;
}

// Fetches url, then hands the pixmap to apply. Guarded per section, so a late result can't land on a row rebuilt since, and by liveness:
// the target widget may have been deleted.
void HomePage::requestLogo(const QString &url, QPointer<QObject> target, std::function<void(const QPixmap &)> apply, const QString &section)
{
    if (url.isEmpty() || !m_logoLoader)
        return;
    const int gen = m_logoGen.value(section);
    QPointer<HomePage> self(this);
    m_logoLoader(url, [self, gen, section, target, apply = std::move(apply)](const QPixmap &pixmap) {
        if (!self || gen != self->m_logoGen.value(section) || pixmap.isNull())
            return;
        if (!target)
            return;
        apply(pixmap);
    });
}
