#pragma once
// Live TV browsing, the full-page category grid and the watch column.
//
// Live TV is two screens, stacked by the main window:
//
// - CategoryGrid: every provider category as a tile, full page, in the provider's own order and under the provider's own names
//   ("UK | SPORTS" stays "UK | SPORTS"), with Favorites, Recently watched and All channels pinned above and one search box, which
//   filters the tiles; Enter with no tile left searches the channels instead.
// - the split view: the category's channels on the left half (the main window's channel pane) and WatchColumn on the right half,
//   the live video on top at 16:9 and WatchInfo under it (channel, what's on now with its progress and description, what's on next).
//
// Neither widget owns channel data: the grid emits categoryChosen(id) and the host drives its headless category model; WatchInfo is
// fed the playing channel and its short-EPG listings.

#include "xtream/models.h"

#include <QAbstractButton>
#include <QEnterEvent>
#include <QElapsedTimer>
#include <QHash>
#include <QJsonValue>
#include <QList>
#include <QListWidget>
#include <QPixmap>
#include <QSet>
#include <QString>
#include <QTimer>
#include <QWidget>

#include <optional>
#include <tuple>

class QLabel;
class QLineEdit;
class QPushButton;
class QVBoxLayout;

// Sentinel ids shared with the main window's headless category model. All channels is the empty optional.
inline const auto FAV_ID = QStringLiteral("__favorites__");
inline const auto RECENT_ID = QStringLiteral("__recent__");
using CategoryId = std::optional<QString>;

inline constexpr int TILE_COLS = 3;  // category rows side by side, fewer only when they'd get narrower than TILE_MIN_W
inline constexpr int TILE_MIN_W = 300;
inline constexpr int TILE_H = 84;    // a category row, the design's: hairline above, no gap below
inline constexpr int TILE_GAP = 40;  // between the columns

QString providerName(const QString &name);  // a category name exactly as the provider wrote it, whitespace tidied

// A list that paints its own solid background. Qt only scrolls an opaque, non-overlapped viewport by moving its pixels and
// repainting the strip that came into view; a transparent one repaints every row, and every widget behind them, on every
// scroll step.
//
// It also paints just the dirty rows (rowPitch: the height of a row). Qt paints every row in the bounding rect of what's
// dirty: with one row changing mid-list, an EPG answer or a moving name, most of the list, in a frame that then misses its
// refresh.
//
// The row under a still mouse only gets its hover look once the list stops, as in a browser: a row passing under the mouse
// would repaint itself and its neighbour mid-scroll. Replacing the scroll bar is what stops Qt doing that on every step,
// because its view connects to the original bar's signals.
class FastList : public QListWidget {
    Q_OBJECT
public:
    FastList(const QString &background, int rowPitch, QWidget *parent = nullptr);

signals:
    void settled();  // the list has stopped moving

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    void onScrolled();
    void checkSettled();

    const QString &m_background;
    int m_rowPitch;
    qint64 m_scrolledAt = 0;
    QTimer m_settleTimer;
};

class CategoryGrid;
class TileList;
class TileDelegate;
class PinTile;
class SearchKeys;

// The Live TV landing page. Feed it setCategories; it emits categoryChosen and channelSearchRequested.
class CategoryGrid : public QWidget {
    Q_OBJECT
public:
    explicit CategoryGrid(QWidget *parent = nullptr);

    void setCategories(const QList<Category> &categories);
    void setCounts(const QHash<QString, int> &counts, std::optional<int> total = std::nullopt);
    void setPinCounts(int favorites, int recent);
    void setPlayingCategory(const CategoryId &id);
    QString displayName(const CategoryId &id) const;  // the provider's name, empty for the pseudo categories
    std::optional<int> countFor(const QString &id) const;
    const CategoryId &playingCategory() const { return m_playing; }
    void focusSearch();
    void scrollToCategory(const CategoryId &id);  // brings its tile into view and makes it the keyboard cursor

    void activateFirst();  // Enter in the search box: the highlighted or first shown tile
    void focusTiles();
    bool listHasFocus() const;
    QSize cellSize() const { return m_cell; }
    int columns() const { return m_cols; }
    void relayout(int width);
    void noteMarquee(int row);  // paint hook: this row's name overflows, so keep it moving
    double marqueeOffset(double textWidth) const;
    void freezeMarqueeForTests() { m_marqueeFrozen = true; }  // names too long for their tile stand still, for a photograph
    QListWidget *list() const;  // the tiles

signals:
    void categoryChosen(const CategoryId &id);
    void channelSearchRequested(const QString &text);

private:
    void updateMeta();
    void rebuild();
    void onQuery(const QString &text);
    void applyQuery();
    void onItem(QListWidgetItem *item);
    void marqueeTick();

    QList<std::pair<QString, QString>> m_cats;  // (id, provider name), provider order
    QHash<QString, QString> m_names;
    QHash<QString, int> m_counts;
    std::optional<int> m_total;
    CategoryId m_playing = QStringLiteral("__none__");
    QString m_query;
    QSize m_cell;
    int m_cols = TILE_COLS;
    QSet<int> m_marqueeRows;
    QElapsedTimer m_marqueeClock;
    bool m_marqueeFrozen = false;
    QTimer m_marquee;
    QLabel *m_meta = nullptr;
    QLineEdit *m_search = nullptr;
    SearchKeys *m_keys = nullptr;
    PinTile *m_pinFav = nullptr;
    PinTile *m_pinRecent = nullptr;
    PinTile *m_pinAll = nullptr;
    QLabel *m_section = nullptr;
    TileList *m_list = nullptr;
    QLabel *m_empty = nullptr;
};

// Short-EPG listings as sorted rows.
struct ListingRow {
    qint64 start;
    qint64 stop;
    QString title;
    QString description;
};
QList<ListingRow> decodeListings(const QJsonValue &listings);

// A programme's progress: a 3 px track, the elapsed part in the room's first colour, and a ringed knob at the edge when knob is set.
class ProgressLine : public QWidget {
public:
    explicit ProgressLine(QWidget *parent = nullptr, bool knob = false);
    void setFraction(double fraction);

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    double m_fraction = 0.0;
    bool m_knob;
};

// One of the two stacked previous/next channel keys beside play: a white pill with an arrow, the number and the name.
class ChannelKey : public QAbstractButton {
public:
    ChannelKey(const QString &arrow, QWidget *parent = nullptr);
    void setChannel(const QString &number, const QString &name);
    QSize sizeHint() const override;

protected:
    void paintEvent(QPaintEvent *event) override;
    void enterEvent(QEnterEvent *event) override;
    void leaveEvent(QEvent *event) override;

private:
    QString m_arrow;
    QString m_number;
    QString m_name;
};

// The volume pill: a white face the room's gradient fills as far as the level, the speaker (mute) on the left, the level on the right.
// Click or drag along it to set the level, any number from 0 at its left end to 100 at its right end; a tap on the speaker mutes, a drag
// from there sets the level too. The wheel nudges it, 5 a notch, finer on a touchpad.
class VolumePill : public QWidget {
    Q_OBJECT
public:
    explicit VolumePill(QWidget *parent = nullptr);
    void setLevel(int volume, bool muted);
    double fillEdge(int level) const;  // where the fill ends at level: the x a click or drag picks it at

signals:
    void muteClicked();
    void volumePicked(int volume);  // a click or drag: set it at once
    void volumeNudged(int delta);   // the wheel: glide by delta

protected:
    void paintEvent(QPaintEvent *event) override;
    void mousePressEvent(QMouseEvent *event) override;
    void mouseMoveEvent(QMouseEvent *event) override;
    void mouseReleaseEvent(QMouseEvent *event) override;
    void wheelEvent(QWheelEvent *event) override;

private:
    int levelAt(int x) const;

    int m_volume = 100;
    bool m_muted = false;
    bool m_dragging = false;
    bool m_speakerPress = false;  // pressed on the speaker and not yet dragged: a release there mutes
    int m_pressX = 0;
    int m_wheel = 0;  // wheel angle not yet turned into a step
};

// Under the video in the split view (the design's Ambient Live TV): the player's controls, what's on in display type, the channel line
// with the programme's progress, and its description beside what's on next. The controls drive the player directly; the host feeds the
// channel, its neighbours and the short-EPG listings. It re-reads the clock itself every half minute.
class WatchInfo : public QWidget {
    Q_OBJECT
public:
    static constexpr int LOGO = 30;
    static constexpr int KEY_W = 196;         // the channel keys left of play
    static constexpr int KEY_W_NARROW = 150;  // in a narrow column, before they go
    static constexpr int BAR_W = 260;         // the programme's progress on the channel line

    explicit WatchInfo(class PlayerController *controller, QWidget *parent = nullptr);

    // The playing channel, an empty name meaning nothing's playing. Clears the listings.
    void setChannel(const QString &name, const QString &sub = {}, const QPixmap &logo = {}, bool favorite = false, std::optional<int> number = std::nullopt);
    void setLogo(const QPixmap &logo);
    void setFavorite(bool on);
    void setListings(const QJsonValue &listings);
    void setNeighbours(const QString &prevNumber, const QString &prevName, const QString &nextNumber, const QString &nextName);
    void syncPlayer();  // re-reads pause, volume and low latency from the player
    QWidget *menuAnchor() const;
    const QString &name() const { return m_name; }

signals:
    void favoriteClicked();
    void fullscreenClicked();
    void pipClicked();
    void multiScreenClicked();
    void menuClicked();
    void zapRequested(int delta);
    void playerChanged();  // the user changed volume, mute or low latency here: worth saving

protected:
    void resizeEvent(QResizeEvent *event) override;
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;

private:
    void refresh();
    void refreshStats();
    void fitTitle();
    // A narrow column can't hold the design's whole row or channel line: these drop whole groups, least useful first, instead of
    // letting fixed-size pieces slide over each other.
    void fitControls();
    void fitMeta();

    class PlayerController *m_controller;
    QList<ListingRow> m_rows;
    QString m_name;
    QString m_title;
    QPixmap m_logoSrc;
    bool m_guide = false;  // the guide knows what's on now: the channel line shows its times and progress
    QWidget *m_controls = nullptr;
    // The row's groups, each carrying the gap before or after it, so a hidden group takes its gap along.
    QWidget *m_keysBox = nullptr;
    QWidget *m_volBox = nullptr;
    QWidget *m_muteBox = nullptr;  // stands in for the volume pill when the pill doesn't fit
    QWidget *m_delayBox = nullptr;
    QWidget *m_lowLatBox = nullptr;
    QWidget *m_formatBox = nullptr;
    QWidget *m_clockBox = nullptr;
    ChannelKey *m_prev = nullptr;
    ChannelKey *m_next = nullptr;
    QAbstractButton *m_play = nullptr;
    QAbstractButton *m_mute = nullptr;
    VolumePill *m_volume = nullptr;
    QLabel *m_delay = nullptr;
    QAbstractButton *m_lowLat = nullptr;
    QLabel *m_tier = nullptr;
    QLabel *m_hdr = nullptr;
    QLabel *m_fps = nullptr;
    QLabel *m_clock = nullptr;
    QAbstractButton *m_pipBtn = nullptr;
    QAbstractButton *m_multiBtn = nullptr;
    QAbstractButton *m_fsBtn = nullptr;
    QAbstractButton *m_menuBtn = nullptr;
    QLabel *m_titleLabel = nullptr;
    QWidget *m_meta = nullptr;
    QLabel *m_logo = nullptr;
    QLabel *m_chName = nullptr;
    QLabel *m_chNum = nullptr;
    QWidget *m_liveBox = nullptr;
    QLabel *m_start = nullptr;
    ProgressLine *m_bar = nullptr;
    QLabel *m_end = nullptr;
    QLabel *m_left = nullptr;
    QWidget *m_lower = nullptr;
    QLabel *m_desc = nullptr;
    QList<std::pair<QLabel *, QLabel *>> m_nextRows;
    QLabel *m_idle = nullptr;
    std::optional<int> m_number;
    QTimer m_tick;
    QTimer m_stats;
};

// The right half of the split view: the video on top at 16:9, as tall as the width allows while leaving WatchInfo at least INFO_MIN
// px, the info under it. setImmersive(true), for fullscreen and PiP, hides the info and lets the video fill the column.
class WatchColumn : public QWidget {
    Q_OBJECT
public:
    static constexpr int INFO_MIN = 330;

    WatchColumn(QWidget *video, WatchInfo *info, QWidget *parent = nullptr);
    void setImmersive(bool on);

protected:
    void resizeEvent(QResizeEvent *event) override;

private:
    void fit();

    QWidget *m_video;
    WatchInfo *m_info;
    bool m_immersive = false;
};
