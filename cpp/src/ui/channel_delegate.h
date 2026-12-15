#pragma once
// The Live TV channel row's delegate, and the small helpers around it. It paints a whole Live TV channel row
// itself: there's no per-row widget and no native item chrome underneath.
//
// A row (68 px, the design's Ambient Live TV) is the channel number, a 34 px round logo (or the channel's initials on a tinted disc),
// then three lines:
//   1. the channel name, its quality suffix moved out into a 4K-gold or HD-green word, and a small star for a favorite;
//   2. a 22 px progress tick and the programme on air, or a quiet category fallback;
//   3. the next show's start and title.
// The playing row is lit, a wash of the room's first colour fading to the right, with the equalizer at its end; hover is a faint wash and
// a white favorite key at the right. Selection, the keyboard cursor, is a slightly stronger wash.
// Names are always left-aligned, even RTL ones. Every line is always reserved, so nothing jumps as EPG answers stream in.

#include "xtream/models.h"

#include <QFont>
#include <QHash>
#include <QPixmap>
#include <QStyledItemDelegate>

#include <functional>
#include <list>
#include <optional>
#include <utility>

constexpr int kRoleId = Qt::UserRole;
constexpr int kRoleProgram = Qt::UserRole + 1;  // the now-playing title: invalid when not known yet, empty when there's none
constexpr int kRoleEpg = Qt::UserRole + 2;      // an EpgLine, or invalid
constexpr int kRowPitch = 70;                   // the row height: a 68 px row and the 2 px gap between rows
constexpr int kRowLogo = 34;                    // the round logo's diameter

// The show on air: the row's progress bar and "21:27 Next show" line.
struct EpgLine {
    qint64 start = 0;
    qint64 stop = 0;
    QString nextTitle;
    qint64 nextStart = 0;
};
Q_DECLARE_METATYPE(EpgLine)

class ChannelDelegate : public QStyledItemDelegate {
    Q_OBJECT
public:
    struct Hooks {
        std::function<const Stream *(int row)> streamAt;
        std::function<qint64()> playingId;  // 0 for nothing playing
        std::function<QPixmap(int row)> logoAt;  // logos aren't stored on the items, so evicting one from its cache really frees it
        std::function<bool(qint64 id)> isFav;
        std::function<void(const Stream &stream)> toggleFav;
        std::function<qint64()> secondId;  // the second screen's channel, also marked as playing; may be left out
    };

    explicit ChannelDelegate(Hooks hooks, QObject *parent = nullptr);

    QSize sizeHint(const QStyleOptionViewItem &option, const QModelIndex &index) const override;
    void paint(QPainter *painter, const QStyleOptionViewItem &option, const QModelIndex &index) const override;
    bool editorEvent(QEvent *event, QAbstractItemModel *model, const QStyleOptionViewItem &option, const QModelIndex &index) override;
    bool helpEvent(QHelpEvent *event, QAbstractItemView *view, const QStyleOptionViewItem &option, const QModelIndex &index) override;

    // True, once, when the click on row was the star button: the view still reports it as a row click, which must not tune in.
    bool takeStarClick(int row);

private:
    struct Fonts {
        QFont name;
        QFont programme;
        QFont number;
        QFont initials;
        QFont nextTime;
        QFont nextTitle;
        QFont chip;
    };
    struct Layout {
        QRectF box;
        QRectF name;
        QRectF programme;
        QRectF next;
    };

    const Fonts &fontSet(const QFont &base) const;
    static Layout rowLayout(const QRect &rect);
    static QRectF starRect(const QRect &rect);
    QPixmap icon(const QString &kind, const QString &color, int size) const;
    QPixmap placeholder(const QString &name, double dpr, const QFont &font) const;
    QPixmap roundLogo(const QPixmap &logo, double dpr) const;
    static double text(QPainter *painter, const QRectF &rect, const QString &value, const QFont &font, const QString &color);

    bool isPlaying(qint64 id) const { return id == m_hooks.playingId() || (m_hooks.secondId && id == m_hooks.secondId()); }

    Hooks m_hooks;
    mutable std::optional<Fonts> m_fonts;
    mutable QHash<QString, QPixmap> m_icons;
    using Placeholder = std::pair<QString, QPixmap>;
    mutable std::list<Placeholder> m_placeholders;
    mutable QHash<QString, std::list<Placeholder>::iterator> m_placeholderIndex;
    int m_starHitRow = -1;  // a press on the star: that release must not play
};
