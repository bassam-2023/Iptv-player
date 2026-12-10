#pragma once
// The TV Guide. A frozen-pane timeline: a sticky 30-minute time ruler at the top, a frozen channel
// column on the left and a scrolling programme grid with an on-air highlight and a red "now" line. The three panes share scrollbars.
// Programme rows are custom-painted, so a long channel list stays cheap: every canvas paints only the rows inside the exposed rect, with
// fonts and metrics built once. The canvases are opaque, painting the room's glow fixed to their content, so scrolling moves their pixels
// and paints just the strip that came into view: what they paint for one moment must match what they painted earlier, so "now" only
// changes with onTick.
//
// Clicking a channel or the programme on air tunes that channel; clicking another programme opens a small detail card; double-clicking
// a row always tunes. Everything acts on release inside the same target, so a mis-click can be aborted by dragging off it.
//
// Pure UI: it emits channelChosen (tune) and epgRequested (lazy, for the rows on screen); the main window does the EPG fetch.

#include "xtream/models.h"

#include <QFont>
#include <QFontMetrics>
#include <QHash>
#include <QWidget>

#include <functional>
#include <optional>

class QAbstractButton;
class QLabel;
class QScrollArea;
class QTimer;

namespace ambient {
class FaceButton;
}

namespace epg {
class RulerCanvas;
class ColumnCanvas;
class GridCanvas;
class DetailCard;

// Every font and metric the canvases need, built once per guide.
struct Fonts {
    Fonts();
    QFont name;
    QFontMetrics nameFm;
    QFont sub;
    QFontMetrics subFm;
    QFont title;
    QFontMetrics titleFm;
    QFont titleAir;
    QFontMetrics titleAirFm;
    QFont time;
    QFontMetrics timeFm;
    QFont num;
    QFont ruler;
    QFontMetrics rulerFm;
    QFont nowTag;
    QFontMetrics nowTagFm;
    QFont note;
    QFontMetrics noteFm;
};
}  // namespace epg

class EpgGuide : public QWidget {
    Q_OBJECT
public:
    using LogoLookup = std::function<QPixmap(const QString &url)>;
    using LogoRequest = std::function<void(const QString &url)>;

    explicit EpgGuide(QWidget *parent = nullptr);

    void setChannels(const QList<Stream> &channels);
    void setProgrammes(qint64 streamId, const QList<Programme> &programmes);
    // Real logos for the channel column: lookup returns the host's cached pixmap or a null one, request fetches it, asked only for the
    // rows on screen; logoArrived repaints them.
    void setLogoSource(LogoLookup lookup, LogoRequest request);
    void logoArrived(const QString &url);
    void setCurrent(std::optional<qint64> streamId);  // highlights the channel that's playing

    QAbstractButton *filterChip() const { return m_filterChip; }
    QLabel *subtitle() const { return m_subtitle; }
    QScrollArea *gridScroll() const { return m_gridSa; }

signals:
    void channelChosen(const Stream &stream);
    void epgRequested(qint64 streamId);
    void listRequested();  // the list chip: pick another list in Live TV

protected:
    void resizeEvent(QResizeEvent *event) override;
    bool eventFilter(QObject *watched, QEvent *event) override;
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;

private:
    friend class HomePageProbe;
    friend class epg::RulerCanvas;
    friend class epg::ColumnCanvas;
    friend class epg::GridCanvas;

    QAbstractButton *navBtn(const QString &icon, const QString &tip);
    double xFor(double ts) const;
    static QRect rowRect(int row, int width);
    std::pair<QColor, QColor> rowPair(int row) const;
    void relayout();
    void refreshHeader();
    void syncNav();
    void page(int step);
    void scrollToNow();
    QPixmap logoFor(const Stream &channel) const;
    std::pair<int, int> visibleRows() const;  // first and last, last < first when none
    QString progTitle(const Programme &prog) const;
    QString nowTitle(qint64 streamId) const;
    bool isStale(qint64 streamId) const;
    const QList<Programme> *rowProgrammes(int row) const;  // empty for no guide data, nullptr while loading
    void tuneRow(int row);
    void setHover(int row);
    void showDetails(int row, const Programme &prog, const QPoint &globalPos);
    void closeDetails();
    void onDetailsWatch();
    QList<int> loadingRows() const;
    void syncPulse();
    void pulseLoadingRows();
    void onVerticalScroll();
    void requestVisible();
    void onTick();

    epg::Fonts m_fonts;
    QList<Stream> m_channels;
    QStringList m_names;
    QHash<qint64, QList<Programme>> m_programmes;
    QHash<qint64, double> m_requested;  // stream id -> request time
    double m_ppm;
    qint64 m_windowStart;
    qint64 m_now;  // what every canvas paints as "now" until the next tick
    std::pair<int, int> m_rowsAsked{0, -1};
    int m_hoverRow = -1;
    std::optional<qint64> m_currentId;
    epg::DetailCard *m_details = nullptr;
    int m_detailsRow = -1;
    LogoLookup m_logoLookup;
    LogoRequest m_logoRequest;

    epg::RulerCanvas *m_ruler = nullptr;
    epg::ColumnCanvas *m_column = nullptr;
    epg::GridCanvas *m_grid = nullptr;
    QScrollArea *m_rulerSa = nullptr;
    QScrollArea *m_colSa = nullptr;
    QScrollArea *m_gridSa = nullptr;
    QWidget *m_title = nullptr;
    QLabel *m_subtitle = nullptr;
    QAbstractButton *m_filterChip = nullptr;
    ambient::FaceButton *m_nowPill = nullptr;
    QAbstractButton *m_dayPrev = nullptr;
    QAbstractButton *m_dayNext = nullptr;
    QLabel *m_empty = nullptr;
    QWidget *m_body = nullptr;
    QTimer *m_tick = nullptr;
    QTimer *m_pulse = nullptr;
};
