#include "ui/channel_delegate.h"

#include "appclock.h"

#include "ui/ambient.h"
#include "ui/icons.h"
#include "ui/textfmt.h"
#include "ui/theme.h"

#include <QAbstractItemView>
#include <QDateTime>
#include <QFontMetrics>
#include <QHelpEvent>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPen>
#include <QRegularExpression>
#include <QStyle>
#include <QToolTip>

#include <cmath>

namespace {

constexpr int kTextFlags = Qt::AlignLeft | Qt::AlignAbsolute | Qt::AlignVCenter;
constexpr int kPlaceholderMax = 256;
constexpr int kStarD = 34;  // the hover favorite key

// theme::qcolor parses its token each time: a row paints several, and the list paints rows while it scrolls.
QColor colorOf(const QString &token)
{
    static QHash<QString, QColor> cache;
    auto it = cache.constFind(token);
    if (it == cache.constEnd())
        it = cache.insert(token, theme::qcolor(token));
    return it.value();
}

QString hhmm(qint64 timestamp)
{
    return QDateTime::fromSecsSinceEpoch(timestamp).toString(QStringLiteral("HH:mm"));
}

QString withoutQualityTail(const QString &name)
{
    static const QRegularExpression tail(QStringLiteral("\\s*[\\(\\[]?\\b(?:4k|uhd|fhd|hd|sd|hevc|h\\.?265)\\+?[\\)\\]]?\\s*$"),
                                         QRegularExpression::CaseInsensitiveOption | QRegularExpression::UseUnicodePropertiesOption);
    QString out = name;
    out.remove(tail);
    return out.trimmed();
}

QRectF cardOf(const QRect &rect)
{
    return QRectF(rect).adjusted(0, 1, 0, -1);
}

// The quality word after the name: the provider's own tier, 4K gold, FHD and HD green.
QString qualityWord(const QString &name)
{
    const QString upper = name.toUpper();
    if (upper.contains(QLatin1String("4K")) || upper.contains(QLatin1String("UHD")))
        return QStringLiteral("4K");
    if (upper.contains(QLatin1String("FHD")))
        return QStringLiteral("FHD");
    if (upper.contains(QLatin1String("HD")) || upper.contains(QLatin1String("HEVC")))
        return QStringLiteral("HD");
    return {};
}

}  // namespace

ChannelDelegate::ChannelDelegate(Hooks hooks, QObject *parent) : QStyledItemDelegate(parent), m_hooks(std::move(hooks))
{
}

QSize ChannelDelegate::sizeHint(const QStyleOptionViewItem &, const QModelIndex &) const
{
    return QSize(0, kRowPitch);
}

const ChannelDelegate::Fonts &ChannelDelegate::fontSet(const QFont &base) const
{
    Q_UNUSED(base);
    if (!m_fonts)
        m_fonts = Fonts{theme::font(17, 600), theme::font(13.5, 400), theme::font(14, 600, 100, true), theme::font(11, 800), theme::font(12.5, 400, 100, true), theme::font(12.5, 400), theme::font(11, 800)};
    return *m_fonts;
}

// The row's parts, the design's: 12 px in, the number in 32 px, a 14 px gap, the logo, a 14 px gap, then the text column.
ChannelDelegate::Layout ChannelDelegate::rowLayout(const QRect &rect)
{
    const QRectF card = cardOf(rect);
    const QRectF box(card.left() + 12 + 32 + 14, card.center().y() - kRowLogo / 2.0, kRowLogo, kRowLogo);
    const double left = box.right() + 14;
    const double right = card.right() - 12;
    const double top = card.center().y() - (21 + 3 + 17 + 3 + 15) / 2.0;
    return {box, QRectF(left, top, right - left, 21), QRectF(left, top + 24, right - left, 17), QRectF(left + 30, top + 44, right - left - 30, 15)};
}

QRectF ChannelDelegate::starRect(const QRect &rect)
{
    const QRectF card = cardOf(rect);
    return QRectF(card.right() - 14 - kStarD, card.center().y() - kStarD / 2.0, kStarD, kStarD);
}

QPixmap ChannelDelegate::icon(const QString &kind, const QString &color, int size) const
{
    const QString key = kind + QLatin1Char('|') + color + QLatin1Char('|') + QString::number(size);
    auto it = m_icons.constFind(key);
    if (it == m_icons.constEnd())
        it = m_icons.insert(key, icons::navIcon(kind, color, size).pixmap(size, size));
    return it.value();
}

QPixmap ChannelDelegate::placeholder(const QString &name, double dpr, const QFont &font) const
{
    const QString key = name + QLatin1Char('@') + QString::number(dpr);
    const auto found = m_placeholderIndex.constFind(key);
    if (found != m_placeholderIndex.constEnd()) {
        m_placeholders.splice(m_placeholders.end(), m_placeholders, found.value());
        return found.value()->second;
    }
    const int edge = qMax(1, static_cast<int>(std::lrint(kRowLogo * dpr)));
    QPixmap pixmap(edge, edge);
    pixmap.setDevicePixelRatio(dpr);
    pixmap.fill(Qt::transparent);
    QPainter p(&pixmap);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::TextAntialiasing, true);
    const QRectF rect(0, 0, kRowLogo, kRowLogo);
    // The channel's initials on a disc tinted by its name, the design's signs.
    const int hue = textfmt::hueFor(name);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor::fromHsl(hue, 110, 52));
    p.drawEllipse(rect);
    p.setPen(QColor(255, 255, 255, 240));
    p.setFont(font);
    p.drawText(rect, Qt::AlignCenter, textfmt::initials(name));
    p.end();
    m_placeholders.emplace_back(key, pixmap);
    m_placeholderIndex.insert(key, std::prev(m_placeholders.end()));
    if (static_cast<int>(m_placeholders.size()) > kPlaceholderMax) {
        m_placeholderIndex.remove(m_placeholders.front().first);
        m_placeholders.pop_front();
    }
    return pixmap;
}

// A logo on the design's dark disc, contained and clipped round. Cached with the placeholders, by the logo's own key.
QPixmap ChannelDelegate::roundLogo(const QPixmap &logo, double dpr) const
{
    const QString key = QStringLiteral("logo:%1@%2").arg(logo.cacheKey()).arg(dpr);
    const auto found = m_placeholderIndex.constFind(key);
    if (found != m_placeholderIndex.constEnd()) {
        m_placeholders.splice(m_placeholders.end(), m_placeholders, found.value());
        return found.value()->second;
    }
    const int edge = qMax(1, static_cast<int>(std::lrint(kRowLogo * dpr)));
    QPixmap pixmap(edge, edge);
    pixmap.setDevicePixelRatio(dpr);
    pixmap.fill(Qt::transparent);
    QPainter p(&pixmap);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    const QRectF rect(0, 0, kRowLogo, kRowLogo);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(0x1C, 0x1E, 0x23));
    p.drawEllipse(rect);
    QPainterPath disc;
    disc.addEllipse(rect);
    p.setClipPath(disc);
    const QSize fit = logo.size().scaled(QSize(kRowLogo - 10, kRowLogo - 10), Qt::KeepAspectRatio);
    p.drawPixmap(QRectF((kRowLogo - fit.width()) / 2.0, (kRowLogo - fit.height()) / 2.0, fit.width(), fit.height()), logo, QRectF(logo.rect()));
    p.end();
    m_placeholders.emplace_back(key, pixmap);
    m_placeholderIndex.insert(key, std::prev(m_placeholders.end()));
    if (static_cast<int>(m_placeholders.size()) > kPlaceholderMax) {
        m_placeholderIndex.remove(m_placeholders.front().first);
        m_placeholders.pop_front();
    }
    return pixmap;
}

double ChannelDelegate::text(QPainter *painter, const QRectF &rect, const QString &value, const QFont &font, const QString &color)
{
    painter->setFont(font);
    painter->setPen(colorOf(color));
    const QFontMetrics fm(font);
    const QString shown = fm.elidedText(value, Qt::ElideRight, qMax(0, static_cast<int>(rect.width())));
    painter->drawText(rect, kTextFlags, shown);
    return fm.horizontalAdvance(shown);
}

void ChannelDelegate::paint(QPainter *painter, const QStyleOptionViewItem &option, const QModelIndex &index) const
{
    const Stream *stream = m_hooks.streamAt(index.row());
    const QString name = index.data(Qt::DisplayRole).toString();
    const QVariant programValue = index.data(kRoleProgram);
    const QString program = programValue.toString();
    const QVariant epgValue = index.data(kRoleEpg);
    const QPixmap logo = m_hooks.logoAt(index.row());
    const bool selected = option.state & QStyle::State_Selected;
    const bool hover = option.state & QStyle::State_MouseOver;
    const bool playing = stream && stream->id == m_hooks.playingId();
    const bool fav = stream && m_hooks.isFav(stream->id);
    const Fonts &fonts = fontSet(option.font);
    // With no guide the row has two lines, centred like the design's: the name and the category drop by half the missing line.
    const bool guide = !program.isEmpty() && epgValue.canConvert<EpgLine>();
    Layout layout = rowLayout(option.rect);
    if (!guide) {
        layout.name.translate(0, 9);
        layout.programme.translate(0, 9);
    }

    painter->save();
    painter->setRenderHint(QPainter::Antialiasing, true);
    painter->setRenderHint(QPainter::SmoothPixmapTransform, true);
    const QRectF card = cardOf(option.rect);
    const QColor lit = ambient::room().a();
    const QPaintDevice *device = painter->device();
    const double dpr = device ? device->devicePixelRatioF() : 1.0;
    painter->setPen(Qt::NoPen);
    if (playing) {
        // Lit by the picture: the room's first colour, fading out to the right.
        QLinearGradient wash(card.left(), 0, card.left() + card.width() * 0.85, 0);
        QColor from = lit;
        from.setAlphaF(0.26f);
        QColor to = lit;
        to.setAlphaF(0.04f);
        wash.setColorAt(0, from);
        wash.setColorAt(1, to);
        painter->setBrush(wash);
        painter->drawRoundedRect(card, 12, 12);
    } else if (selected || hover) {
        painter->setBrush(QColor(255, 255, 255, selected ? 14 : 10));
        painter->drawRoundedRect(card, 12, 12);
    }

    // The number, then the round logo or the initials.
    if (stream && stream->num && *stream->num != 0) {
        painter->setFont(fonts.number);
        painter->setPen(QColor(playing ? theme::TEXT_HI : theme::TEXT_FAINT));
        painter->drawText(QRectF(card.left() + 12, card.top(), 32, card.height()), Qt::AlignLeft | Qt::AlignAbsolute | Qt::AlignVCenter, QString::number(*stream->num));
    }
    if (!logo.isNull())
        painter->drawPixmap(layout.box.topLeft(), roundLogo(logo, dpr));
    else
        painter->drawPixmap(layout.box.topLeft(), placeholder(name.isEmpty() ? QStringLiteral("?") : name, dpr, fonts.initials));

    // The right end: the equalizer on the playing row, the white favorite key on a hovered one.
    double trail = card.right() - 12;
    if (playing) {
        const QRectF eq(card.right() - 12 - 6 - 21, card.center().y() - 9, 21, 18);
        ambient::paintEqualizer(painter, eq, appclock::now(), lit);
        trail = eq.left() - 12;
    } else if (hover && stream) {
        const QRectF key = starRect(option.rect);
        painter->setPen(Qt::NoPen);
        painter->setBrush(QColor(theme::FACE));
        painter->drawEllipse(key);
        painter->drawPixmap(QPointF(key.center().x() - 9, key.center().y() - 9), ambient::icon(fav ? QStringLiteral("favorite_on") : QStringLiteral("favorite"), 18, dpr));
        trail = key.left() - 12;
    }

    // The name, its quality word, and a star for a favorite.
    const QString quality = qualityWord(name);
    QString shown = !quality.isEmpty() ? withoutQualityTail(name) : name;
    if (shown.isEmpty())
        shown = name;
    const int qualityW = quality.isEmpty() ? 0 : QFontMetrics(fonts.chip).horizontalAdvance(quality);
    const int favW = fav ? 13 + 8 : 0;
    const double avail = qMax(0.0, trail - layout.name.left() - (qualityW ? qualityW + 8 : 0) - favW);
    const QRectF nameBox(layout.name.left(), layout.name.top(), avail, layout.name.height());
    const double drawn = text(painter, nameBox, shown, fonts.name, playing ? theme::WHITE : (selected || hover) ? theme::TEXT_HI : theme::TEXT);
    double x = layout.name.left() + drawn;
    if (!quality.isEmpty()) {
        painter->setFont(fonts.chip);
        painter->setPen(QColor(quality == QLatin1String("4K") ? theme::GOLD : theme::OK));
        const QFontMetrics nm(fonts.name);
        const QFontMetrics qm(fonts.chip);
        // On the name's baseline.
        const double baseline = layout.name.top() + (layout.name.height() - nm.height()) / 2.0 + nm.ascent();
        painter->drawText(QPointF(x + 8, baseline), quality);
        x += 8 + qm.horizontalAdvance(quality);
    }
    if (fav)
        painter->drawPixmap(QPointF(x + 8, layout.name.center().y() - 6.5), ambient::icon(QStringLiteral("favorite_on"), 13, dpr, QColor(theme::TEXT)));

    // Line 2: a 22 px tick of the show's progress and what's on, or a quiet category line, so every row keeps the same rhythm.
    if (guide) {
        const EpgLine epg = epgValue.value<EpgLine>();
        const double now = appclock::now();
        const double fraction = qBound(0.0, (now - static_cast<double>(epg.start)) / qMax(1.0, static_cast<double>(epg.stop - epg.start)), 1.0);
        const QRectF bar(layout.programme.left(), layout.programme.center().y() - 1, 22, 2);
        painter->setPen(Qt::NoPen);
        painter->setBrush(QColor(255, 255, 255, 36));
        painter->drawRect(bar);
        painter->setBrush(playing ? lit : QColor(255, 255, 255, 140));
        painter->drawRect(QRectF(bar.left(), bar.top(), bar.width() * fraction, 2));
        const QRectF nowBox(bar.right() + 8, layout.programme.top(), layout.programme.right() - bar.right() - 8 - (trail < layout.programme.right() ? layout.programme.right() - trail : 0), layout.programme.height());
        text(painter, nowBox, program, fonts.programme, theme::TEXT_SOFT);
        // Line 3: when the next show starts, and what it is.
        const QRectF nextBox(layout.next.left(), layout.next.top(), qMax(0.0, trail - layout.next.left()), layout.next.height());
        if (!epg.nextTitle.isEmpty()) {
            const double tw = text(painter, nextBox, hhmm(epg.nextStart ? epg.nextStart : epg.stop), fonts.nextTime, theme::TEXT_FAINT) + 8;
            text(painter, nextBox.adjusted(tw, 0, 0, 0), epg.nextTitle, fonts.nextTitle, theme::TEXT_FAINT);
        } else {
            const qint64 left = qMax<qint64>(0, static_cast<qint64>(std::floor((static_cast<double>(epg.stop) - now) / 60.0)));
            text(painter, nextBox, left >= 60 ? QStringLiteral("%1 h %2 min left").arg(left / 60).arg(left % 60) : QStringLiteral("%1 min left").arg(left), fonts.nextTime, theme::TEXT_FAINT);
        }
    } else {
        const QString line2 = !program.isEmpty() ? program : stream ? textfmt::cleanName(stream->category) : QString();
        if (!line2.isEmpty())
            text(painter, QRectF(layout.programme.left(), layout.programme.top(), qMax(0.0, trail - layout.programme.left()), layout.programme.height()), line2, fonts.programme,
                 !program.isEmpty() ? theme::TEXT_SOFT : theme::TEXT_FAINT);
    }
    painter->restore();
}

bool ChannelDelegate::editorEvent(QEvent *event, QAbstractItemModel *model, const QStyleOptionViewItem &option, const QModelIndex &index)
{
    const QEvent::Type type = event->type();
    if (type == QEvent::MouseButtonPress || type == QEvent::MouseButtonRelease) {
        auto *mouse = static_cast<QMouseEvent *>(event);
        if (mouse->button() == Qt::LeftButton) {
            const Stream *stream = m_hooks.streamAt(index.row());
            const bool onStar = stream && stream->id != m_hooks.playingId() && (option.state & QStyle::State_MouseOver) && starRect(option.rect).contains(mouse->position());
            if (type == QEvent::MouseButtonPress) {
                m_starHitRow = onStar ? index.row() : -1;
                return onStar;
            }
            if (onStar && m_starHitRow == index.row()) {
                m_hooks.toggleFav(*stream);
                return true;
            }
        }
    }
    return QStyledItemDelegate::editorEvent(event, model, option, index);
}

bool ChannelDelegate::takeStarClick(int row)
{
    const bool hit = m_starHitRow == row;
    m_starHitRow = -1;
    return hit;
}

bool ChannelDelegate::helpEvent(QHelpEvent *event, QAbstractItemView *view, const QStyleOptionViewItem &option, const QModelIndex &index)
{
    // A tooltip with the full name and programme, only when either is actually elided in the row.
    if (event->type() != QEvent::ToolTip || !index.isValid())
        return QStyledItemDelegate::helpEvent(event, view, option, index);
    const QString name = index.data(Qt::DisplayRole).toString();
    const QString program = index.data(kRoleProgram).toString();
    const Fonts &fonts = fontSet(option.font);
    const Layout layout = rowLayout(option.rect);
    // -60: the number, star and quality chip also eat width.
    const bool clipped = QFontMetrics(fonts.name).horizontalAdvance(name) > layout.name.width() - 60 || QFontMetrics(fonts.programme).horizontalAdvance(program) > layout.programme.width();
    if (clipped)
        QToolTip::showText(event->globalPos(), program.isEmpty() ? name : name + QLatin1Char('\n') + program, view);
    else
        QToolTip::hideText();
    return true;
}
