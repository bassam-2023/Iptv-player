#include "ui/theme.h"

#include "ui/ambient.h"
#include "ui/svg_icons.h"

#include <QApplication>
#include <QCache>
#include <QCoreApplication>
#include <QDir>
#include <QElapsedTimer>
#include <QFile>
#include <QFontDatabase>
#include <QGraphicsBlurEffect>
#include <QGraphicsDropShadowEffect>
#include <QGraphicsPixmapItem>
#include <QGraphicsScene>
#include <QHash>
#include <QIcon>
#include <QImage>
#include <QLabel>
#include <QMenu>
#include <QPainter>
#include <QPaintEvent>
#include <QPixmap>
#include <QProxyStyle>
#include <QPushButton>
#include <QStyleOption>
#include <QTimer>
#include <QWidgetAction>

#include <algorithm>
#include <cmath>
#include <numbers>

namespace theme {

const QString APP_BG = QStringLiteral("#000000");
const QString SURFACE = QStringLiteral("#0E0F12");
const QString SURFACE_DEEP = QStringLiteral("#000000");
const QString CARD = QStringLiteral("#121317");
const QString RAISED = QStringLiteral("#1A1C21");
const QString PANEL = QStringLiteral("#0E0F12");

const QString FACE = QStringLiteral("#F4F5F7");
const QString INK = QStringLiteral("#15161A");
const QString INK_SOFT = QStringLiteral("#5F636B");

QString ACCENT;
QString ACCENT_HI;
QString ACCENT_DEEP;
QString ACCENT_FILL;
QString ACCENT_LINE;
QString ACCENT_HOVER;
QString ACCENT_PRESS;
QString ACCENT_WASH;
QString GRAD_HERO;
QString GRAD_ACCENT;
QString GRAD_ACCENT_HOVER;
QString GRAD_ACCENT_PRESS;
QString ACCENT_KEY;

const QString TEXT_HI = QStringLiteral("#F4F5F7");
const QString TEXT = QStringLiteral("#D3D6DB");
const QString TEXT_SOFT = QStringLiteral("#A3A7AF");
const QString TEXT_DIM = QStringLiteral("#8C9099");
const QString TEXT_FAINT = QStringLiteral("#73777F");
const QString TEXT_DISABLED = QStringLiteral("#5E626A");

const QString LIVE = QStringLiteral("#FF4559");
const QString LIVE_HI = QStringLiteral("#FF6B7C");
const QString LIVE_FILL = QStringLiteral("rgba(255,69,89,46)");
const QString LIVE_LINE = QStringLiteral("rgba(255,69,89,102)");
const QString OK = QStringLiteral("#3DDC97");
const QString GOLD = QStringLiteral("#F0B85A");

const QString DANGER = QStringLiteral("#D6203A");
const QString DANGER_HI = QStringLiteral("#FF6B7C");
const QString DANGER_SOFT = QStringLiteral("#FFB3BE");
const QString DANGER_FILL = QStringLiteral("rgba(255,69,89,26)");
const QString DANGER_LINE = QStringLiteral("rgba(255,69,89,80)");
const QString RATING = QStringLiteral("#F0B85A");
const QString ON_OK = QStringLiteral("#052016");
const QString ON_GOLD = QStringLiteral("#201708");
const QString WHITE = QStringLiteral("#FFFFFF");
const QString TOGGLE_OFF = QStringLiteral("#2E3036");

const QString TITLE_SEP = QStringLiteral("#3A3C42");
const QString WIN_BTN = QStringLiteral("#8C9099");
const QString WIN_BTN_HI = QStringLiteral("#D3D6DB");

const QString BORDER = QStringLiteral("rgba(255,255,255,20)");
const QString BORDER_STRONG = QStringLiteral("rgba(255,255,255,26)");
const QString HAIRLINE = QStringLiteral("rgba(255,255,255,14)");
const QString WHITE_HOVER = QStringLiteral("rgba(255,255,255,16)");
const QString GLASS = QStringLiteral("rgba(255,255,255,31)");
const QString GLASS_HOVER = QStringLiteral("rgba(255,255,255,48)");

const QString DELAY_TINT = QStringLiteral("#8FD3FF");
const QString OSD_TEXT = QStringLiteral("#F4F5F7");

QString UI_FONT = QStringLiteral("Segoe UI");
QString MONO_FONT = QStringLiteral("Consolas");

QString STYLESHEET;
QString OSD_STYLE;

namespace {

#include "ui/theme_qss_template.inc"

// Hues deliberately steer clear of the reserved signal colours, so an accent can never be mistaken for an
// on-air, HD or 4K signal.
const QList<AccentPreset> kPresets = {
    {"violet", "Violet", "#7C6CFF", "#9A8CFF", "#5B4BE0", "#8B7BFF", "#6A57F5", "#3FA9FF"},
    {"blue", "Blue", "#4C8DFF", "#7AABFF", "#2F6BE0", "#5C9AFF", "#3A78F0", "#22D3C5"},
    {"cyan", "Cyan", "#22B8CF", "#5AD2E3", "#1690A3", "#34C5DB", "#1BA2B8", "#7C6CFF"},
    {"magenta", "Magenta", "#D04FD6", "#E07FE4", "#A332AA", "#DB63E0", "#B63FBD", "#FF8A3D"},
    {"orange", "Orange", "#FF8A3D", "#FFAA70", "#E06A1F", "#FF9A55", "#F2772A", "#D04FD6"},
};

const QString *tokenByName(QStringView name)
{
    static const QHash<QString, const QString *> tokens = {
#define IPTV_TOKEN(n) {QStringLiteral(#n), &n}
        IPTV_TOKEN(APP_BG),       IPTV_TOKEN(SURFACE),      IPTV_TOKEN(SURFACE_DEEP), IPTV_TOKEN(CARD),
        IPTV_TOKEN(RAISED),       IPTV_TOKEN(PANEL),        IPTV_TOKEN(ACCENT),       IPTV_TOKEN(ACCENT_HI),
        IPTV_TOKEN(ACCENT_DEEP),  IPTV_TOKEN(ACCENT_FILL),  IPTV_TOKEN(ACCENT_LINE),  IPTV_TOKEN(ACCENT_HOVER),
        IPTV_TOKEN(ACCENT_PRESS), IPTV_TOKEN(ACCENT_WASH),  IPTV_TOKEN(GRAD_HERO),    IPTV_TOKEN(GRAD_ACCENT),
        IPTV_TOKEN(GRAD_ACCENT_HOVER), IPTV_TOKEN(GRAD_ACCENT_PRESS), IPTV_TOKEN(TEXT_HI), IPTV_TOKEN(TEXT),
        IPTV_TOKEN(TEXT_SOFT),    IPTV_TOKEN(TEXT_DIM),     IPTV_TOKEN(TEXT_FAINT),   IPTV_TOKEN(TEXT_DISABLED),
        IPTV_TOKEN(LIVE),         IPTV_TOKEN(LIVE_HI),      IPTV_TOKEN(LIVE_FILL),    IPTV_TOKEN(LIVE_LINE),
        IPTV_TOKEN(OK),           IPTV_TOKEN(GOLD),         IPTV_TOKEN(DANGER),       IPTV_TOKEN(DANGER_HI),
        IPTV_TOKEN(DANGER_SOFT),  IPTV_TOKEN(DANGER_FILL),  IPTV_TOKEN(DANGER_LINE),  IPTV_TOKEN(RATING),
        IPTV_TOKEN(ON_OK),        IPTV_TOKEN(ON_GOLD),      IPTV_TOKEN(WHITE),        IPTV_TOKEN(TOGGLE_OFF),
        IPTV_TOKEN(TITLE_SEP),    IPTV_TOKEN(WIN_BTN),      IPTV_TOKEN(WIN_BTN_HI),   IPTV_TOKEN(BORDER),
        IPTV_TOKEN(BORDER_STRONG), IPTV_TOKEN(HAIRLINE),    IPTV_TOKEN(WHITE_HOVER),  IPTV_TOKEN(GLASS),
        IPTV_TOKEN(GLASS_HOVER),  IPTV_TOKEN(DELAY_TINT),   IPTV_TOKEN(OSD_TEXT),     IPTV_TOKEN(MONO_FONT),
        IPTV_TOKEN(UI_FONT),      IPTV_TOKEN(FACE),         IPTV_TOKEN(INK),          IPTV_TOKEN(INK_SOFT),
#undef IPTV_TOKEN
    };
    const auto it = tokens.constFind(name.toString());
    return it == tokens.constEnd() ? nullptr : it.value();
}

QString uiAssetDir()
{
    return QDir::tempPath() + QStringLiteral("/IPTVPlayer-ui");
}

QString uiAsset(const QString &name)
{
    return uiAssetDir() + QLatin1Char('/') + name + QLatin1Char('-') + ACCENT_KEY + QStringLiteral(".png");
}

// The few images QSS can only take as files, from the SVG icon set, tinted for the current accent.
void writeUiAssets()
{
    if (!QCoreApplication::instance())
        return;
    QDir().mkpath(uiAssetDir());
    const struct {
        const char *name;
        const char *kind;
        const QString &color;
    } assets[] = {{"check", "check_mark", ACCENT_HI}, {"chevron", "chevron", TEXT_DIM}};
    for (const auto &asset : assets) {
        const QString path = uiAsset(QString::fromLatin1(asset.name));
        if (QFile::exists(path))
            continue;
        const QPixmap pm = svg_icons::render(QString::fromLatin1(asset.kind), asset.color, 32, 1.0, 2.6);
        if (!pm.isNull())
            pm.save(path, "PNG");  // cosmetic only: menus fall back to Qt's default indicator
    }
}

// Evaluates one expression the stylesheet templates use. Keep the templates to these forms.
QString evaluate(QStringView e)
{
    if (e.startsWith(u"_rgba(")) {
        const QStringView inner = e.sliced(6, e.size() - 7);
        const qsizetype comma = inner.lastIndexOf(u',');
        return rgba(evaluate(inner.first(comma).trimmed()), inner.sliced(comma + 1).trimmed().toInt());
    }
    if (e.startsWith(u"_mix(")) {
        const QStringView inner = e.sliced(5, e.size() - 6);
        const qsizetype second = inner.lastIndexOf(u',');
        const qsizetype first = inner.first(second).lastIndexOf(u',');
        return mix(evaluate(inner.first(first).trimmed()), evaluate(inner.sliced(first + 1, second - first - 1).trimmed()),
                   inner.sliced(second + 1).trimmed().toDouble());
    }
    if (e.startsWith(u"_ui_asset('")) {
        const QStringView name = e.sliced(11, e.size() - 13);
        return uiAsset(name.toString());
    }
    if (e.startsWith(u"ACCENT_PRESETS['")) {
        const QStringView rest = e.sliced(16);
        const QStringView key = rest.first(rest.indexOf(u'\''));
        for (const AccentPreset &preset : kPresets)
            if (key == QLatin1String(preset.key))
                return QString::fromLatin1(preset.accent);
    }
    if (const QString *token = tokenByName(e))
        return *token;
    if (e.size() >= 2 && e.front() == u'\'' && e.back() == u'\'')
        return e.sliced(1, e.size() - 2).toString();
    qFatal("theme: a stylesheet expression this build can't evaluate");
    return {};
}

template <size_t N>
QString renderTemplate(const char *const (&parts)[N])
{
    QString text;
    for (const char *part : parts)
        text += QString::fromUtf8(part);
    QString out;
    out.reserve(text.size() + 4096);
    qsizetype at = 0;
    const QStringView view(text);
    while (true) {
        const qsizetype open = view.indexOf(u"@{", at);
        if (open < 0) {
            out += view.sliced(at);
            return out;
        }
        out += view.sliced(at, open - at);
        const qsizetype close = view.indexOf(u"}@", open + 2);
        out += evaluate(view.sliced(open + 2, close - open - 2));
        at = close + 2;
    }
}

void loadFonts()
{
    QDir fonts(assetsDir() + QStringLiteral("/fonts"));
    const QStringList files = fonts.entryList({QStringLiteral("*.ttf"), QStringLiteral("*.otf")}, QDir::Files);
    for (const QString &file : files)
        QFontDatabase::addApplicationFont(fonts.filePath(file));
    const QStringList families = QFontDatabase::families();
    if (families.contains(QLatin1String("Bricolage Grotesque")))
        UI_FONT = QStringLiteral("Bricolage Grotesque");
    else if (families.contains(QLatin1String("Hanken Grotesk")))
        UI_FONT = QStringLiteral("Hanken Grotesk");
    // Arabic channel and category names: Bricolage has no Arabic, so Noto Sans Arabic answers for those letters.
    if (families.contains(QLatin1String("Noto Sans Arabic")))
        QFont::insertSubstitution(UI_FONT, QStringLiteral("Noto Sans Arabic"));
    if (qEnvironmentVariableIsSet("IPTV_FONT_DEBUG")) {
        for (const QString &family : families)
            if (family.contains(QLatin1String("Bricolage")) || family.contains(QLatin1String("Noto Sans Arabic")))
                qInfo("font family: %s styles: %s", qPrintable(family), qPrintable(QFontDatabase::styles(family).join(QLatin1String(", "))));
    }
    if (families.contains(QLatin1String("JetBrains Mono")))
        MONO_FONT = QStringLiteral("JetBrains Mono");
}

// Pre-blurred shadow templates: QGraphicsBlurEffect's radius that reproduces QGraphicsDropShadowEffect's
// falloff for the same nominal blur (measured: profiles match within a couple of alpha levels).
constexpr double kBlurToShadow = 0.4;

QImage shadowTemplate(int w, int h, double radius, int blur, QRgb color, qreal dpr)
{
    static QCache<QString, QImage> cache(32);
    const QString key = QStringLiteral("%1 %2 %3 %4 %5 %6").arg(QString::number(w), QString::number(h), QString::number(radius), QString::number(blur),
                                                                 QString::number(color), QString::number(dpr));
    if (const QImage *hit = cache.object(key))
        return *hit;
    const int pw = qMax(1, static_cast<int>(std::lrint((w + 2 * blur) * dpr)));
    const int ph = qMax(1, static_cast<int>(std::lrint((h + 2 * blur) * dpr)));
    QImage src(pw, ph, QImage::Format_ARGB32_Premultiplied);
    src.fill(0);
    {
        QPainter p(&src);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor::fromRgba(color));
        const double r = std::min({radius, w / 2.0, h / 2.0}) * dpr;
        p.drawRoundedRect(QRectF(blur * dpr, blur * dpr, w * dpr, h * dpr), r, r);
    }
    QImage out = src;
    if (blur > 0) {
        QGraphicsScene scene;
        auto *item = new QGraphicsPixmapItem(QPixmap::fromImage(src));
        auto *effect = new QGraphicsBlurEffect;
        effect->setBlurRadius(blur * dpr * kBlurToShadow);
        item->setGraphicsEffect(effect);
        scene.addItem(item);
        out = QImage(pw, ph, QImage::Format_ARGB32_Premultiplied);
        out.fill(0);
        QPainter p(&out);
        scene.render(&p, QRectF(0, 0, pw, ph), QRectF(0, 0, pw, ph));
    }
    cache.insert(key, new QImage(out));
    return out;
}

struct Slice {
    int srcPos;
    int srcLen;
    int dstPos;
    int dstLen;
};

// Runs that stretch the 1 px middle line of a src-long template to dst (dst >= src).
QList<Slice> nineSlices(int src, int dst)
{
    if (dst <= src)
        return {{0, src, 0, src}};
    const int middle = src / 2;
    const int tail = src - middle - 1;
    return {{0, middle, 0, middle}, {middle, 1, middle, dst - middle - tail}, {middle + 1, tail, dst - tail, tail}};
}

// The full shadow for a w x h card, padded by blur, from a size-capped template: past 2*(radius+blur) a
// rounded rect's shadow is a pure straight edge, so resizing a long OSD bar never re-blurs.
QPixmap shadowPixmap(int w, int h, double radius, int blur, QRgb color, qreal dpr)
{
    const int core = 2 * static_cast<int>(std::ceil(radius + blur)) + 2;
    const QImage tpl = shadowTemplate(qMin(w, core), qMin(h, core), radius, blur, color, dpr);
    const int ow = qMax(1, static_cast<int>(std::lrint((w + 2 * blur) * dpr)));
    const int oh = qMax(1, static_cast<int>(std::lrint((h + 2 * blur) * dpr)));
    QImage out = tpl;
    if (tpl.width() != ow || tpl.height() != oh) {
        out = QImage(ow, oh, QImage::Format_ARGB32_Premultiplied);
        out.fill(0);
        QPainter p(&out);
        for (const Slice &x : nineSlices(tpl.width(), ow))
            for (const Slice &y : nineSlices(tpl.height(), oh))
                p.drawImage(QRect(x.dstPos, y.dstPos, x.dstLen, y.dstLen), tpl, QRect(x.srcPos, y.srcPos, x.srcLen, y.srcLen));
    }
    QPixmap pm = QPixmap::fromImage(out);
    pm.setDevicePixelRatio(dpr);
    return pm;
}

const auto kShadowProperty = "_theme_shadow";

// A sibling of the target, stacked just under it, painting a cached pre-blurred pixmap. Mouse-transparent,
// never focusable, not part of any layout. Tracks the target through an event filter and dies with it.
// While the target has no parent or is a window, it's parked, hidden, as the target's own child.
class ShadowUnderlay : public QWidget {
public:
    ShadowUnderlay(QWidget *target, int blur, int y, int alpha, double radius, const std::optional<QString> &color) : QWidget(target), m_target(target)
    {
        setAttribute(Qt::WA_TransparentForMouseEvents, true);
        setFocusPolicy(Qt::NoFocus);
        hide();
        configure(blur, y, alpha, radius, color);
        target->installEventFilter(this);
        connect(target, &QObject::destroyed, this, &QObject::deleteLater);
        attach();
    }

    void configure(int blur, int y, int alpha, double radius, const std::optional<QString> &color)
    {
        QColor c = color ? QColor(*color) : QColor(0, 0, 0);
        c.setAlpha(qBound(0, alpha, 255));
        m_blur = qMax(0, blur);
        m_y = y;
        m_radius = qMax(0.0, radius);
        m_rgba = c.rgba();
        m_pixmap = QPixmap();
        syncGeometry();
        update();
    }

protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (watched != m_target)
            return false;
        switch (event->type()) {
        case QEvent::Move:
        case QEvent::Resize:
            syncGeometry();
            break;
        case QEvent::Show:
            if (host() && parentWidget() == host()) {
                syncGeometry();
                stackUnder(m_target);
                show();
            }
            break;
        case QEvent::Hide:
            if (parentWidget() != m_target)
                hide();
            break;
        case QEvent::ParentChange:
            attach();
            break;
        case QEvent::ZOrderChange:
            if (host() && parentWidget() == host())
                stackUnder(m_target);
            break;
        default:
            break;
        }
        return false;
    }

    void paintEvent(QPaintEvent *) override
    {
        const int w = width() - 2 * m_blur;
        const int h = height() - 2 * m_blur;
        if (w <= 0 || h <= 0)
            return;
        qreal dpr = devicePixelRatioF();
        if (dpr <= 0)
            dpr = 1.0;
        const QSize size(w, h);
        if (m_pixmap.isNull() || size != m_pixmapSize || dpr != m_pixmapDpr) {
            m_pixmap = shadowPixmap(w, h, m_radius, m_blur, m_rgba, dpr);
            m_pixmapSize = size;
            m_pixmapDpr = dpr;
        }
        QPainter p(this);
        p.drawPixmap(0, 0, m_pixmap);
    }

private:
    QWidget *host() const { return m_target->isWindow() ? nullptr : m_target->parentWidget(); }

    void attach()
    {
        QWidget *h = host();
        if (!h) {
            if (parentWidget() != m_target)
                setParent(m_target);
            hide();
            return;
        }
        if (parentWidget() != h)
            setParent(h);  // setParent hides; visibility is synced below
        stackUnder(m_target);
        syncGeometry();
        setVisible(m_target->isVisible());
    }

    void syncGeometry()
    {
        if (parentWidget() == m_target)
            return;
        const QRect g = m_target->geometry();
        setGeometry(g.x() - m_blur, g.y() - m_blur + m_y, g.width() + 2 * m_blur, g.height() + 2 * m_blur);
    }

    QWidget *m_target;
    int m_blur = 0;
    int m_y = 0;
    double m_radius = 0.0;
    QRgb m_rgba = 0;
    QPixmap m_pixmap;
    QSize m_pixmapSize;
    qreal m_pixmapDpr = 0.0;
};

// The design's menu row (AmMenus): 42 px, the icon in the room's gradient, then the label; at the right a white disc with a check
// when it's on, a white key cap with its shortcut, or a grey chevron to its submenu. A danger row (its action's "danger" property)
// is red. The card painter below draws them: with an app stylesheet, Qt's stylesheet style paints a QMenu's rows itself and never asks
// the app style. The menu's "menuIconPx" property sizes its icons (18 by default; a playlist's avatar is bigger).
constexpr int kMenuRowHeight = 42;
constexpr int kMenuPad = 12;
constexpr int kMenuTrail = 26;

int menuIconPx(const QWidget *w)
{
    const QVariant px = w ? w->property("menuIconPx") : QVariant();
    return px.isValid() ? px.toInt() : 18;
}

void drawMenuRow(const QStyleOptionMenuItem *mi, QPainter *p, const QWidget *w, bool danger)
{
    p->save();
    p->setRenderHint(QPainter::Antialiasing, true);
    const QRectF row = QRectF(mi->rect);
    const bool enabled = mi->state & QStyle::State_Enabled;
    if ((mi->state & QStyle::State_Selected) && enabled) {
        p->setPen(Qt::NoPen);
        p->setBrush(QColor(255, 255, 255, 15));
        p->drawRoundedRect(row, 12, 12);
    }
    const qreal dpr = p->device()->devicePixelRatioF();
    double x = row.left() + kMenuPad;
    const double mid = row.center().y();
    if (!mi->icon.isNull()) {
        const int px = menuIconPx(w);
        const QPixmap pix = mi->icon.pixmap(QSize(px, px), dpr, enabled ? QIcon::Normal : QIcon::Disabled);
        p->drawPixmap(QPointF(x, mid - px / 2.0), pix);
        x += px + 12;
    } else if (mi->maxIconWidth > 0) {
        x += menuIconPx(w) + 12;  // line the labels up with the rows that have one
    }

    // The trailing part.
    double right = row.right() - kMenuPad;
    const qsizetype tab = mi->text.indexOf(QLatin1Char('\t'));
    const QString label = tab >= 0 ? mi->text.left(tab) : mi->text;
    const QString shortcut = tab >= 0 ? mi->text.mid(tab + 1) : QString();
    p->setOpacity(enabled ? 1.0 : 0.4);
    if (mi->menuItemType == QStyleOptionMenuItem::SubMenu) {
        const int px = 16;
        p->drawPixmap(QPointF(right - px, mid - px / 2.0), ambient::icon(QStringLiteral("chevron"), px, dpr, QColor(0x8C, 0x90, 0x99)));
        right -= px + 12;
    } else if (mi->checkType != QStyleOptionMenuItem::NotCheckable && mi->checked) {
        const QRectF disc(right - 24, mid - 12, 24, 24);
        p->setPen(Qt::NoPen);
        p->setBrush(QColor(FACE));
        p->drawEllipse(disc);
        p->drawPixmap(QPointF(disc.left() + 5, disc.top() + 5), ambient::icon(QStringLiteral("check"), 14, dpr));
        right -= 24 + 12;
    } else if (!shortcut.isEmpty()) {
        const QFont capFont = font(12, 800);
        const double w2 = std::max<double>(kMenuTrail, QFontMetricsF(capFont).horizontalAdvance(shortcut) + 16);
        const QRectF cap(right - w2, mid - 13, w2, 26);
        p->setPen(Qt::NoPen);
        p->setBrush(QColor(FACE));
        p->drawRoundedRect(cap, 13, 13);
        p->setFont(capFont);
        p->setPen(QColor(INK));
        p->drawText(cap, Qt::AlignCenter, shortcut);
        right -= w2 + 12;
    }

    p->setFont(mi->font);
    p->setPen(danger ? QColor(0xFF, 0x6B, 0x7C) : QColor(0xE6, 0xE8, 0xEC));
    const QRectF text(x, row.top(), std::max(0.0, right - x), row.height());
    const QString shown = p->fontMetrics().elidedText(label, Qt::ElideRight, int(text.width()), Qt::TextShowMnemonic);
    p->drawText(text, Qt::AlignVCenter | Qt::AlignLeft | Qt::TextHideMnemonic, shown);
    p->restore();
}

// Paints every QMenu: its rounded card, the design's near-black with a faint hairline (Qt skips a stylesheet background on a translucent
// popup on Windows), and its rows (drawMenuRow), in place of QMenu's own paint. A QWidgetAction's widget (a MenuHeader) paints itself.
class MenuCardPainter : public QObject {
protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (event->type() != QEvent::Paint)
            return false;
        auto *menu = qobject_cast<QMenu *>(watched);
        if (!menu)
            return false;
        QPainter p(menu);
        p.setRenderHint(QPainter::Antialiasing, true);
        const QRectF r = QRectF(menu->rect()).adjusted(0.5, 0.5, -0.5, -0.5);
        p.setPen(QColor(255, 255, 255, 23));
        p.setBrush(QColor(0x0E, 0x0F, 0x12));
        p.drawRoundedRect(r, 22, 22);

        const QList<QAction *> actions = menu->actions();
        const bool anyIcon = std::any_of(actions.begin(), actions.end(), [](const QAction *a) { return a->isVisible() && !a->isSeparator() && !a->icon().isNull(); });
        const QRect clip = menu->contentsRect();
        p.setClipRect(clip);
        for (QAction *action : actions) {
            if (!action->isVisible() || qobject_cast<QWidgetAction *>(action))
                continue;
            const QRect geometry = menu->actionGeometry(action);
            if (!geometry.isValid() || !geometry.intersects(clip))
                continue;
            if (action->isSeparator()) {
                p.setPen(Qt::NoPen);
                p.setBrush(QColor(255, 255, 255, 20));
                p.drawRect(QRectF(geometry.left() + 8, geometry.center().y(), geometry.width() - 16, 1));
                continue;
            }
            QStyleOptionMenuItem mi;
            mi.initFrom(menu);
            mi.rect = geometry;
            mi.state = QStyle::State_None;
            if (action->isEnabled() && menu->isEnabled())
                mi.state |= QStyle::State_Enabled;
            if (menu->activeAction() == action && action->isEnabled())
                mi.state |= QStyle::State_Selected;
            mi.menuItemType = action->menu() ? QStyleOptionMenuItem::SubMenu : QStyleOptionMenuItem::Normal;
            mi.checkType = action->isCheckable() ? QStyleOptionMenuItem::NonExclusive : QStyleOptionMenuItem::NotCheckable;
            mi.checked = action->isChecked();
            mi.icon = action->icon();
            mi.maxIconWidth = anyIcon ? 1 : 0;
            mi.text = action->text();
            mi.font = action->font().resolve(menu->font());
            drawMenuRow(&mi, &p, menu, action->property("danger").toBool());
        }
        return true;  // QMenu's own paint would draw the rows again, Qt's way
    }
};

// The tooltip's rounded card under the label text: the QTipLabel window is frameless and translucent, and
// its QSS background transparent, so the corners show what's behind the tip.
class TipCardPainter : public QObject {
protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (event->type() == QEvent::Paint) {
            auto *tip = static_cast<QWidget *>(watched);
            QPainter p(tip);
            p.setRenderHint(QPainter::Antialiasing, true);
            // Ambient: a white pill, dark text.
            p.setPen(Qt::NoPen);
            p.setBrush(QColor(FACE));
            const QRectF r = QRectF(tip->rect()).adjusted(0.5, 0.5, -0.5, -0.5);
            p.drawRoundedRect(r, r.height() / 2.0, r.height() / 2.0);
        }
        return false;
    }
};

QPixmap dimmedPixmap(const QPixmap &pixmap, double opacity = 0.35)
{
    QPixmap out(pixmap.size());
    out.setDevicePixelRatio(pixmap.devicePixelRatio());
    out.fill(Qt::transparent);
    QPainter p(&out);
    p.setOpacity(opacity);
    p.drawPixmap(0, 0, pixmap);
    return out;
}

// Push buttons take focus from Tab only, so a mouse click never leaves a focus ring behind or steals focus
// from the video or list the user is driving with the keyboard. Also rounded glass menus and tooltips, and a
// dark-theme disabled icon look: 35% opacity instead of Qt's grey wash, which lightens glyphs on this palette.
class TabFocusStyle : public QProxyStyle {
public:
    using QProxyStyle::polish;

    void polish(QWidget *w) override
    {
        const auto makeGlass = [](QWidget *popup) {
            popup->setWindowFlags(popup->windowFlags() | Qt::FramelessWindowHint | Qt::NoDropShadowWindowHint);
            popup->setAttribute(Qt::WA_TranslucentBackground, true);
        };
        if (auto *menu = qobject_cast<QMenu *>(w); menu && !menu->testAttribute(Qt::WA_TranslucentBackground)) {
            makeGlass(menu);
            static MenuCardPainter painter;
            menu->installEventFilter(&painter);
        } else if (qstrcmp(w->metaObject()->className(), "QTipLabel") == 0 && !w->testAttribute(Qt::WA_TranslucentBackground)) {
            makeGlass(w);
            static TipCardPainter painter;
            w->installEventFilter(&painter);
        }
        if (auto *button = qobject_cast<QPushButton *>(w)) {
            // Caption buttons are mouse-only in every native app. Left in the tab chain, WinMin grabbed the
            // initial focus on startup and showed a stray focus wash.
            const QString name = button->objectName();
            if (name == QLatin1String("WinMin") || name == QLatin1String("WinMax") || name == QLatin1String("WinClose"))
                button->setFocusPolicy(Qt::NoFocus);
            else if (button->focusPolicy() == Qt::StrongFocus)
                button->setFocusPolicy(Qt::TabFocus);
        }
        QProxyStyle::polish(w);
    }

    QSize sizeFromContents(ContentsType type, const QStyleOption *option, const QSize &size, const QWidget *widget) const override
    {
        if (type == CT_MenuItem) {
            if (const auto *mi = qstyleoption_cast<const QStyleOptionMenuItem *>(option); mi && mi->menuItemType != QStyleOptionMenuItem::Separator) {
                // The label's width (QMenu adds a shortcut's) plus the padding, the icon and room for the trailing disc, cap or chevron.
                const int icon = mi->maxIconWidth > 0 ? menuIconPx(widget) + 12 : 0;
                return {kMenuPad + icon + size.width() + 12 + kMenuTrail + kMenuPad, kMenuRowHeight};
            }
        }
        return QProxyStyle::sizeFromContents(type, option, size, widget);
    }

    QPixmap generatedIconPixmap(QIcon::Mode mode, const QPixmap &pixmap, const QStyleOption *option) const override
    {
        if (mode == QIcon::Disabled && !pixmap.isNull())
            return dimmedPixmap(pixmap);
        return QProxyStyle::generatedIconPixmap(mode, pixmap, option);
    }
};

void setFocusVisible(QWidget *widget, bool visible)
{
    if (widget->property("focusVisible").toBool() == visible)
        return;
    widget->setProperty("focusVisible", visible);
    // Re-evaluate the widget's QSS and its direct child labels', for rules like
    // #Parent[focusVisible="true"] #ChildLabel. Direct children only: a focused scroll area must not repolish a
    // whole page of labels.
    const auto repolish = [](QWidget *w) {
        w->style()->unpolish(w);
        w->style()->polish(w);
    };
    repolish(widget);
    const QList<QLabel *> labels = widget->findChildren<QLabel *>(Qt::FindDirectChildrenOnly);
    for (QLabel *label : labels)
        repolish(label);
    widget->update();
}

// The app-wide stand-in for CSS :focus-visible. Tracks whether the last input was the keyboard or the pointer
// and, on every focus change, sets a focusVisible property on the widget gaining focus: true only for
// keyboard-driven focus. Startup focus, click focus and focus moved by code after a click stay ring-less.
class FocusVisibility : public QObject {
public:
    using QObject::QObject;

protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        switch (event->type()) {
        case QEvent::KeyPress:
            m_keyboard = true;
            break;
        case QEvent::MouseButtonPress:
        case QEvent::MouseButtonDblClick:
        case QEvent::TouchBegin:
            m_keyboard = false;
            break;
        case QEvent::FocusIn:
            if (watched->isWidgetType()) {
                const Qt::FocusReason reason = static_cast<QFocusEvent *>(event)->reason();
                setFocusVisible(static_cast<QWidget *>(watched),
                                m_keyboard || reason == Qt::TabFocusReason || reason == Qt::BacktabFocusReason || reason == Qt::ShortcutFocusReason);
            }
            break;
        case QEvent::FocusOut:
            if (watched->isWidgetType())
                setFocusVisible(static_cast<QWidget *>(watched), false);
            break;
        default:
            break;
        }
        return false;
    }

private:
    bool m_keyboard = false;
};

bool g_liveDotFrozen = false;

}  // namespace

QString assetsDir()
{
    static const QString dir = qEnvironmentVariable("IPTV_ASSETS_DIR", QCoreApplication::applicationDirPath() + QStringLiteral("/assets"));
    return dir;
}

const QList<AccentPreset> &accentPresets()
{
    return kPresets;
}

QString setAccent(const QString &wanted)
{
    const AccentPreset *preset = &kPresets[0];
    for (const AccentPreset &candidate : kPresets)
        if (wanted == QLatin1String(candidate.key))
            preset = &candidate;
    ACCENT = QString::fromLatin1(preset->accent);
    ACCENT_HI = QString::fromLatin1(preset->hi);
    ACCENT_DEEP = QString::fromLatin1(preset->deep);
    ACCENT_FILL = rgba(ACCENT, 36);
    ACCENT_LINE = rgba(ACCENT, 102);
    ACCENT_HOVER = rgba(ACCENT, 60);
    ACCENT_PRESS = rgba(ACCENT, 110);
    ACCENT_WASH = rgba(ACCENT, 20);
    const auto gradient = [](const QString &a, const QString &b) {
        return QStringLiteral("qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 %1, stop:1 %2)").arg(a, b);
    };
    GRAD_ACCENT = gradient(QString::fromLatin1(preset->grad0), QString::fromLatin1(preset->grad1));
    GRAD_ACCENT_HOVER = gradient(ACCENT_HI, ACCENT);
    GRAD_ACCENT_PRESS = gradient(QString::fromLatin1(preset->grad1), ACCENT_DEEP);
    // A deep accent-tinted wash for the hero billboard.
    const QString heroBase = QStringLiteral("#13142A");
    GRAD_HERO = QStringLiteral("qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 %1, stop:0.55 %2, stop:1 #121420)")
                    .arg(mix(ACCENT, heroBase, 0.085), mix(ACCENT, heroBase, 0.02));
    ACCENT_KEY = QString::fromLatin1(preset->key);
    writeUiAssets();
    STYLESHEET = renderTemplate(kMainQssParts);
    OSD_STYLE = renderTemplate(kOsdQssParts);
    return ACCENT_KEY;
}

void applyTheme(QApplication *app)
{
    loadFonts();
    if (!dynamic_cast<TabFocusStyle *>(app->style()))
        app->setStyle(new TabFocusStyle);
    static FocusVisibility *focusVisibility = nullptr;
    if (!focusVisibility) {
        focusVisibility = new FocusVisibility(app);
        app->installEventFilter(focusVisibility);
    }
    app->setFont(QFont(UI_FONT, 10));
    if (ACCENT.isEmpty())
        setAccent(QString::fromLatin1(DEFAULT_ACCENT));
    writeUiAssets();
    STYLESHEET = renderTemplate(kMainQssParts);  // now with the fonts' real names
    app->setStyleSheet(STYLESHEET);
}

QFont mono(int sizePx, QFont::Weight weight)
{
    QFont f(MONO_FONT);
    f.setPixelSize(qMax(1, sizePx));
    f.setWeight(weight);
    f.setStyleHint(QFont::Monospace);
    return f;
}

QFont font(double px, int weight, double width, bool tnum)
{
    QFont f(UI_FONT);
    f.setPixelSize(qMax(1, static_cast<int>(std::lrint(px))));
    f.setWeight(static_cast<QFont::Weight>(weight));
    if (UI_FONT == QLatin1String("Bricolage Grotesque")) {
        // The design as it renders: its pages ask for narrower widths and optical sizes, but the face they're drawn with has the default
        // width and optical size only, and that is the look the screens were signed off on. width stays in the signature for when the
        // design's renders take it up.
        Q_UNUSED(width);
        f.setVariableAxis(QFont::Tag("wght"), static_cast<float>(weight));
        f.setVariableAxis(QFont::Tag("wdth"), 100.0f);
        f.setVariableAxis(QFont::Tag("opsz"), 14.0f);
    }
    if (tnum)
        f.setFeature(QFont::Tag("tnum"), 1);
    return f;
}

QFont display(double px, int weight, double width, double trackingEm)
{
    QFont f = font(px, weight, width);
    f.setLetterSpacing(QFont::AbsoluteSpacing, px * trackingEm);
    return f;
}

QColor qcolor(const QString &token)
{
    if (token.startsWith(QLatin1String("rgba("))) {
        const QList<QStringView> parts = QStringView(token).sliced(5, token.size() - 6).split(u',');
        if (parts.size() == 4)
            return QColor(parts[0].trimmed().toInt(), parts[1].trimmed().toInt(), parts[2].trimmed().toInt(), parts[3].trimmed().toInt());
    }
    return QColor(token);
}

QString rgba(const QString &hexColor, int alpha)
{
    const QColor c(hexColor);
    return QStringLiteral("rgba(%1,%2,%3,%4)").arg(QString::number(c.red()), QString::number(c.green()), QString::number(c.blue()), QString::number(alpha));
}

QString mix(const QString &color, const QString &base, double t)
{
    const QColor a(color);
    const QColor b(base);
    const auto channel = [t](int x, int y) { return static_cast<int>(std::lrint(y + (x - y) * t)); };
    return QColor(channel(a.red(), b.red()), channel(a.green(), b.green()), channel(a.blue(), b.blue())).name().toUpper();
}

void addShadow(QWidget *widget, int blur, int y, int alpha, double radius, const std::optional<QString> &color)
{
    if (auto *existing = widget->property(kShadowProperty).value<QObject *>()) {
        static_cast<ShadowUnderlay *>(existing)->configure(blur, y, alpha, radius, color);
        return;
    }
    widget->setProperty(kShadowProperty, QVariant::fromValue<QObject *>(new ShadowUnderlay(widget, blur, y, alpha, radius, color)));
}

void addGlow(QWidget *widget, const QString &color, int blur, int alpha)
{
    auto *effect = new QGraphicsDropShadowEffect(widget);
    effect->setBlurRadius(blur);
    effect->setXOffset(0);
    effect->setYOffset(0);
    QColor c(color);
    c.setAlpha(alpha);
    effect->setColor(c);
    widget->setGraphicsEffect(effect);
}

QFont track(const QFont &font, double px)
{
    QFont f(font);
    f.setLetterSpacing(QFont::AbsoluteSpacing, px);
    return f;
}

void track(QWidget *widget, double px)
{
    widget->setFont(track(widget->font(), px));
}

// ----------------------------------------------------------------------------- LiveDot --- //

namespace {
constexpr int kLivePeriodMs = 1600;
constexpr int kLiveTickMs = 50;
constexpr double kLiveLow = 0.35;  // opacity at the bottom of the pulse
}  // namespace

LiveDot::LiveDot(const QString &color, int size, QWidget *parent, Schedule schedule)
    : QWidget(parent), m_color(color), m_schedule(std::move(schedule)), m_alpha(m_color.alpha()), m_clock(new QElapsedTimer), m_timer(new QTimer(this))
{
    setFixedSize(size, size);
    m_clock->start();
    m_timer->setInterval(kLiveTickMs);
    connect(m_timer, &QTimer::timeout, this, [this] { tick(); });
}

LiveDot::~LiveDot()
{
    delete m_clock;
}

void LiveDot::freezeForTests(bool frozen)
{
    g_liveDotFrozen = frozen;
}

int LiveDot::phaseAlpha() const
{
    if (g_liveDotFrozen)
        return m_color.alpha();
    const double t = static_cast<double>(m_clock->elapsed() % kLivePeriodMs) / kLivePeriodMs;
    const double k = 0.5 + 0.5 * std::cos(2.0 * std::numbers::pi * t);  // 1 to 0 to 1
    return static_cast<int>(std::lrint(m_color.alpha() * (kLiveLow + (1.0 - kLiveLow) * k)));
}

void LiveDot::tick()
{
    if (phaseAlpha() != m_alpha) {
        if (m_schedule)
            m_schedule([this] { repaintNow(); });
        else
            repaintNow();
    }
}

void LiveDot::repaintNow()
{
    m_alpha = phaseAlpha();  // the phase when it actually paints
    update();
}

void LiveDot::showEvent(QShowEvent *event)
{
    m_alpha = phaseAlpha();
    m_timer->start();
    QWidget::showEvent(event);
}

void LiveDot::hideEvent(QHideEvent *event)
{
    m_timer->stop();
    QWidget::hideEvent(event);
}

void LiveDot::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    QColor c(m_color);
    c.setAlpha(m_alpha);
    p.setBrush(c);
    p.drawEllipse(rect());
}

// --------------------------------------------------------------------- focus, the rail --- //

FocusGlow::FocusGlow(QWidget *widget, const std::optional<QString> &color, int blur, int alpha)
    : QObject(widget), m_widget(widget), m_color(color), m_blur(blur), m_alpha(alpha)
{
    widget->installEventFilter(this);
}

bool FocusGlow::eventFilter(QObject *watched, QEvent *event)
{
    if (watched == m_widget) {
        if (event->type() == QEvent::FocusIn)
            addGlow(m_widget, m_color.value_or(ACCENT), m_blur, m_alpha);
        else if (event->type() == QEvent::FocusOut)
            m_widget->setGraphicsEffect(nullptr);
    }
    return false;
}

void drawActiveRail(QPainter *painter, const QRect &rect, const std::optional<QString> &color, int width, int inset)
{
    painter->save();
    painter->setRenderHint(QPainter::Antialiasing, true);
    painter->setPen(Qt::NoPen);
    painter->setBrush(QColor(color.value_or(ACCENT)));
    const QRectF bar(rect.left(), rect.top() + inset, width, rect.height() - 2 * inset);
    painter->drawRoundedRect(bar, width / 2.0, width / 2.0);
    painter->restore();
}

bool focusVisible(const QWidget *widget)
{
    return widget->hasFocus() && widget->property("focusVisible").toBool();
}

}  // namespace theme
