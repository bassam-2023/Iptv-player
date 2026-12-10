#include "ui/epg_guide.h"

#include "appclock.h"

#include "perf_trace.h"
#include "ui/ambient.h"
#include "ui/home_page_p.h"
#include "ui/icons.h"
#include "ui/motion.h"
#include "ui/textfmt.h"
#include "ui/theme.h"
#include "ui/widgets.h"

#include <QApplication>
#include <QDateTime>
#include <QElapsedTimer>
#include <QEvent>
#include <QFrame>
#include <QGridLayout>
#include <QHBoxLayout>
#include <QHelpEvent>
#include <QLabel>
#include <QLinearGradient>
#include <QLocale>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPushButton>
#include <QRadialGradient>
#include <QScreen>
#include <QScrollArea>
#include <QScrollBar>
#include <QStyle>
#include <QTimer>
#include <QToolTip>
#include <QVBoxLayout>

#include <algorithm>
#include <cmath>
#include <list>

namespace {

constexpr double PX_PER_MIN = 5.5;  // the minimum horizontal scale, widened to fill the pane
constexpr int COL_W = 300;
constexpr int COL_SPACE = 12;  // between the channel column and the timeline
constexpr int ROW_H = 66;
constexpr int ROW_GAP = 8;
constexpr int ROW_STRIDE = ROW_H + ROW_GAP;
constexpr int RULER_BAR = 34;              // the ruler's ticks and times, over a hairline
constexpr int RULER_H = RULER_BAR + 10;    // and the 10 px above the first row, where the now-line already runs
constexpr int HEAD_GAP = 22;               // from the subtitle to the ruler
constexpr int BACK_MIN = 30;
constexpr int FWD_MIN = 180;
constexpr int TOTAL_MIN = BACK_MIN + FWD_MIN;
const int TIMELINE_W = static_cast<int>(TOTAL_MIN * PX_PER_MIN);
constexpr int BLOCK_TOP = 6;  // a programme block inside the 66px row
constexpr int BLOCK_H = 54;
constexpr int BLOCK_GAP = 6;  // between one programme and the next
constexpr int STALE_S = 20;  // a fetch unanswered this long reads as "no data"
constexpr int PULSE_MS = 90;  // the skeleton shimmer's frame interval

// The left column's layout inside COL_W: padding, channel number, gap, logo disc, gap, name over what's on, padding.
constexpr int COL_PAD_L = 12;
constexpr int COL_NUM_W = 30;
constexpr int COL_GAP = 14;
constexpr int COL_LOGO = 34;
constexpr int COL_PAD_R = 14;
constexpr int COL_TEXT_X = COL_PAD_L + COL_NUM_W + COL_GAP + COL_LOGO + COL_GAP;
constexpr int EQ_W = 21;  // the playing row's equalizer
const QList<Programme> NO_PROGRAMMES;  // a row whose answer never came: no guide data

double wallTime()
{
    return appclock::now();
}

// Python's floor division, for a timeline that can start before zero.
qint64 floorDiv(qint64 a, qint64 b)
{
    qint64 q = a / b;
    if ((a % b != 0) && ((a < 0) != (b < 0)))
        --q;
    return q;
}

qint64 pyMod(qint64 a, qint64 b)
{
    return a - floorDiv(a, b) * b;
}

QColor tint(const QString &token, int alpha)
{
    QColor c(token);
    c.setAlpha(alpha);
    return c;
}

QColor alphaF(QColor c, double a)
{
    c.setAlphaF(static_cast<float>(a));
    return c;
}

// The row indices intersecting rect, for paint culling.
std::pair<int, int> rowSpan(const QRect &rect, int count)
{
    if (count <= 0)
        return {0, -1};
    const int first = std::max(0, static_cast<int>(floorDiv(rect.top(), ROW_STRIDE)));
    const int last = std::min(count - 1, static_cast<int>(floorDiv(rect.bottom(), ROW_STRIDE)));
    return {first, last};
}

// The timeline's left edge: BACK_MIN before now, floored to the half hour so the first slot is whole, with no clipped sliver.
qint64 windowStart()
{
    return floorDiv(static_cast<qint64>(wallTime()) - BACK_MIN * 60, 1800) * 1800;
}

QString hhmm(qint64 ts)
{
    return QDateTime::fromSecsSinceEpoch(ts).toString(QStringLiteral("HH:mm"));
}

QString esc(QString text)
{
    return text.replace(QLatin1Char('&'), QLatin1String("&amp;")).replace(QLatin1Char('<'), QLatin1String("&lt;")).replace(QLatin1Char('>'), QLatin1String("&gt;"));
}

QString progTooltip(const Programme &prog)
{
    QString title = textfmt::cleanName(prog.title);
    if (title.isEmpty())
        title = QStringLiteral("Untitled");
    QString desc = textfmt::cleanName(prog.description);
    const QList<uint> points = desc.toUcs4();
    if (points.size() > 220)
        desc = QString::fromUcs4(reinterpret_cast<const char32_t *>(points.constData()), 219) + QStringLiteral("…");
    const QString head = QStringLiteral("<b>%1</b><br>%2 – %3").arg(esc(title), hhmm(prog.start), hhmm(prog.end));
    return head + (desc.isEmpty() ? QString() : QStringLiteral("<br><br>") + esc(desc));
}

QScrollArea *frozenScroll(QWidget *widget)
{
    auto *sa = new QScrollArea;
    sa->setObjectName(QStringLiteral("EpgScroll"));
    sa->setWidgetResizable(false);
    sa->setFrameShape(QFrame::NoFrame);
    sa->setFocusPolicy(Qt::NoFocus);
    sa->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    sa->setVerticalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    sa->setWidget(widget);
    return sa;
}

}  // namespace

namespace epg {

Fonts::Fonts()
    : name(theme::font(15.5, 600)), nameFm(name), sub(theme::font(13)), subFm(sub), title(theme::font(14, 500)), titleFm(title),
      titleAir(theme::font(14, 700)), titleAirFm(titleAir), time(theme::font(12, 400, 100, true)), timeFm(time), num(theme::font(14, 600, 100, true)),
      ruler(theme::font(13, 400, 100, true)), rulerFm(ruler), nowTag(theme::font(12.5, 800, 100, true)), nowTagFm(nowTag), note(theme::font(14)),
      noteFm(note)
{
}

// The time ruler: a tick and a time every half hour over a hairline, and the red "now" tag riding above the now-line.
class RulerCanvas : public QWidget {
public:
    explicit RulerCanvas(EpgGuide *guide) : m_g(guide)
    {
        setObjectName(QStringLiteral("EpgRuler"));
        setAttribute(Qt::WA_OpaquePaintEvent, true);  // moved by its pixels
        setFixedSize(TIMELINE_W, RULER_H);
    }

protected:
    void paintEvent(QPaintEvent *event) override
    {
        const EpgGuide *g = m_g;
        const Fonts &f = g->m_fonts;
        QPainter p(this);
        // The room, fixed to the window: a scroll repaints the ruler, so the glow stays where the header's is.
        ambient::paintRoom(&p, this, event->rect());
        p.setRenderHint(QPainter::Antialiasing, true);
        const qint64 ws = g->m_windowStart;
        qint64 first = ws - pyMod(ws, 1800);
        if (first < ws)
            first += 1800;
        const qint64 now = g->m_now;
        const double nx = g->xFor(static_cast<double>(now));
        std::optional<QRectF> tag;
        QString nowText;
        if (0 <= nx && nx <= width()) {
            nowText = hhmm(now);
            const double tw = f.nowTagFm.horizontalAdvance(nowText) + 20;
            tag = QRectF(std::clamp(nx - tw / 2.0, 0.0, std::max(0.0, width() - tw)), 2, tw, 24);
        }
        // A 1 x 10 tick, then the time 7 px after it, the pair centred on a line whose bottom sits 8 px above the hairline. A time the tag
        // would cover is left out.
        const int lineH = f.rulerFm.height();
        const double top = RULER_BAR - 8 - lineH;
        const QColor tick(255, 255, 255, 51);
        const QColor label(theme::TEXT_DIM);
        p.setFont(f.ruler);
        p.setPen(label);
        for (qint64 t = first; t <= ws + TOTAL_MIN * 60; t += 1800) {
            const double x = std::floor(g->xFor(static_cast<double>(t)));
            const QString text = hhmm(t);
            if (tag && tag->adjusted(-6, 0, 6, 0).intersects(QRectF(x, top, 8 + f.rulerFm.horizontalAdvance(text), lineH)))
                continue;
            p.fillRect(QRectF(x, top + (lineH - 10) / 2.0, 1, 10), tick);
            p.drawText(QPointF(x + 8, top + f.rulerFm.ascent()), text);
        }
        p.fillRect(QRectF(0, RULER_BAR - 1, width(), 1), QColor(255, 255, 255, 20));
        if (tag) {
            p.fillRect(QRectF(nx - 1, RULER_BAR, 2, RULER_H - RULER_BAR), QColor(theme::LIVE));
            p.setPen(Qt::NoPen);
            p.setBrush(QColor(theme::LIVE));
            p.drawRoundedRect(*tag, 12, 12);
            p.setPen(Qt::black);
            p.setFont(f.nowTag);
            p.drawText(*tag, Qt::AlignCenter, nowText);
        }
    }

private:
    EpgGuide *m_g;
};

// The frozen channel column. A click, released inside the same row, tunes.
class ColumnCanvas : public QWidget {
public:
    explicit ColumnCanvas(EpgGuide *guide) : m_g(guide)
    {
        setObjectName(QStringLiteral("EpgChannelCol"));
        setAttribute(Qt::WA_OpaquePaintEvent, true);
        setCursor(Qt::PointingHandCursor);
        setMouseTracking(true);
        setFixedWidth(COL_W);
    }

protected:
    int rowAt(const QMouseEvent *event) const
    {
        const double y = event->position().y();
        const int row = static_cast<int>(std::floor(y / ROW_STRIDE));
        return 0 <= y && std::fmod(y, ROW_STRIDE) < ROW_H ? row : -1;
    }

    void mousePressEvent(QMouseEvent *event) override
    {
        if (event->button() == Qt::LeftButton)
            m_pressRow = rowAt(event);
    }

    void mouseReleaseEvent(QMouseEvent *event) override
    {
        const int row = std::exchange(m_pressRow, -1);
        if (event->button() == Qt::LeftButton && row >= 0 && row == rowAt(event))
            m_g->tuneRow(row);
    }

    void mouseMoveEvent(QMouseEvent *event) override { m_g->setHover(rowAt(event)); }

    void leaveEvent(QEvent *event) override
    {
        m_g->setHover(-1);
        QWidget::leaveEvent(event);
    }

    void paintEvent(QPaintEvent *event) override
    {
        const EpgGuide *g = m_g;
        const Fonts &f = g->m_fonts;
        QPainter p(this);
        // The room, fixed to the window: a scroll repaints the column, so the glow stays where the header's is.
        ambient::paintRoom(&p, this, event->rect());
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setRenderHint(QPainter::SmoothPixmapTransform, true);
        const qreal dpr = devicePixelRatioF();
        const QColor lit = ambient::room().a();
        const auto [first, last] = rowSpan(event->rect(), static_cast<int>(g->m_channels.size()));
        for (int i = first; i <= last; ++i) {
            const Stream &ch = g->m_channels.at(i);
            const QString &name = g->m_names.at(i);
            const int y = i * ROW_STRIDE;
            const bool playing = g->m_currentId == ch.id;
            const QRectF cell(0, y, COL_W, ROW_H);
            if (playing) {
                // What's playing: a wash of the picture's colour, fading out across the cell.
                QLinearGradient wash(cell.topLeft(), cell.topRight());
                wash.setColorAt(0, alphaF(lit, 0.26));
                wash.setColorAt(0.9, alphaF(lit, 0.04));
                wash.setColorAt(1, alphaF(lit, 0.04));
                QPainterPath path;
                path.addRoundedRect(cell, 14, 14);
                p.fillPath(path, wash);
            } else if (i == g->m_hoverRow) {
                QPainterPath path;
                path.addRoundedRect(cell, 14, 14);
                p.fillPath(path, QColor(255, 255, 255, 15));
            }
            if (ch.num && *ch.num) {
                p.setPen(QColor(playing ? theme::TEXT_HI : theme::TEXT_FAINT));
                p.setFont(f.num);
                p.drawText(QRectF(COL_PAD_L, y, COL_NUM_W, ROW_H), Qt::AlignVCenter | Qt::AlignLeft, QString::number(*ch.num));
            }
            p.drawPixmap(QPointF(COL_PAD_L + COL_NUM_W + COL_GAP, y + (ROW_H - COL_LOGO) / 2.0), ambient::logoDisc(g->logoFor(ch), name, COL_LOGO, dpr));
            const int textW = COL_W - COL_TEXT_X - COL_PAD_R - (playing ? EQ_W + COL_GAP : 0);
            QString sub = g->nowTitle(ch.id);
            if (sub.isEmpty())
                sub = QStringLiteral("Live");
            const int top = y + (ROW_H - (f.nameFm.height() + 3 + f.subFm.height())) / 2;
            p.setPen(QColor(theme::TEXT_HI));
            p.setFont(f.name);
            p.drawText(COL_TEXT_X, top + f.nameFm.ascent(), f.nameFm.elidedText(name, Qt::ElideRight, textW));
            p.setPen(QColor(theme::TEXT_DIM));
            p.setFont(f.sub);
            p.drawText(COL_TEXT_X, top + f.nameFm.height() + 3 + f.subFm.ascent(), f.subFm.elidedText(sub, Qt::ElideRight, textW));
            if (playing)
                ambient::paintEqualizer(&p, QRectF(COL_W - COL_PAD_R - EQ_W, y + ROW_H / 2.0 - 9, EQ_W, 18), 0.35, lit);
        }
    }

private:
    EpgGuide *m_g;
    int m_pressRow = -1;
};

// The programme timeline. Click the on-air block, or double-click the row, to tune; click any other block for its details; hover for a
// tooltip. A row, with the gap under it, is drawn once and blitted from then on, as scrolling repaints a row's new pixels every frame;
// only a row still loading, which shimmers, is painted live.
class GridCanvas : public QWidget {
public:
    explicit GridCanvas(EpgGuide *guide) : m_g(guide)
    {
        setObjectName(QStringLiteral("EpgGrid"));
        setAttribute(Qt::WA_OpaquePaintEvent, true);
        setMouseTracking(true);
    }

    void dropCache() { m_rows.clear(); }

protected:
    struct Hit {
        int row = -1;
        const Programme *prog = nullptr;
        bool operator==(const Hit &o) const { return row == o.row && prog == o.prog; }
    };

    // The row and the programme under pos; row -1: in a gap.
    Hit hit(const QPointF &pos) const
    {
        const double y = pos.y();
        const int row = static_cast<int>(std::floor(y / ROW_STRIDE));
        if (y < 0 || std::fmod(y, ROW_STRIDE) >= ROW_H || !(0 <= row && row < m_g->m_channels.size()))
            return {};
        const auto found = m_g->m_programmes.constFind(m_g->m_channels.at(row).id);
        if (found == m_g->m_programmes.constEnd())
            return {row, nullptr};
        const double x = pos.x();
        for (const Programme &prog : *found)
            if (m_g->xFor(static_cast<double>(prog.start)) <= x && x < m_g->xFor(static_cast<double>(prog.end)))
                return {row, &prog};
        return {row, nullptr};
    }

    void mousePressEvent(QMouseEvent *event) override
    {
        if (event->button() == Qt::LeftButton)
            m_press = hit(event->position());
    }

    void mouseReleaseEvent(QMouseEvent *event) override
    {
        const std::optional<Hit> press = std::exchange(m_press, std::nullopt);
        if (event->button() != Qt::LeftButton || !press)
            return;
        const Hit at = hit(event->position());
        if (at.row < 0 || !(at == *press) || !at.prog)
            return;
        const double now = wallTime();
        if (at.prog->start <= now && now < at.prog->end)
            m_g->tuneRow(at.row);
        else
            m_g->showDetails(at.row, *at.prog, mapToGlobal(event->position().toPoint()));
    }

    void mouseDoubleClickEvent(QMouseEvent *event) override
    {
        if (event->button() == Qt::LeftButton) {
            const Hit at = hit(event->position());
            if (at.row >= 0) {
                m_g->closeDetails();
                m_g->tuneRow(at.row);
            }
        }
    }

    void mouseMoveEvent(QMouseEvent *event) override
    {
        const Hit at = hit(event->position());
        m_g->setHover(at.row);
        if (at.prog != m_hoverProg) {
            m_hoverProg = at.prog;
            if (at.row >= 0)
                update(EpgGuide::rowRect(at.row, width()));
        }
        setCursor(at.prog ? Qt::PointingHandCursor : Qt::ArrowCursor);
    }

    void leaveEvent(QEvent *event) override
    {
        m_g->setHover(-1);
        if (m_hoverProg) {
            m_hoverProg = nullptr;
            update();
        }
        QWidget::leaveEvent(event);
    }

    bool event(QEvent *event) override
    {
        if (event->type() == QEvent::ToolTip) {
            auto *help = static_cast<QHelpEvent *>(event);
            const Hit at = hit(QPointF(help->pos()));
            if (at.prog) {
                QToolTip::showText(help->globalPos(), progTooltip(*at.prog), this);
            } else {
                QToolTip::hideText();
                event->ignore();
            }
            return true;
        }
        return QWidget::event(event);
    }

    void paintEvent(QPaintEvent *event) override
    {
        EpgGuide *g = m_g;
        const QRect clip = event->rect();
        QPainter p(this);
        // The room, fixed to the window, under rows drawn on clear pictures: a scroll repaints the grid, so the glow never moves.
        ambient::paintRoom(&p, this, clip);
        const int count = static_cast<int>(g->m_channels.size());
        const auto [first, last] = rowSpan(clip, count);
        for (int i = first; i <= last; ++i) {
            const QList<Programme> *progs = g->rowProgrammes(i);
            const int y = i * ROW_STRIDE;
            if (!progs) {
                p.setRenderHint(QPainter::Antialiasing, true);
                paintRow(p, i, y, nullptr);
            } else {
                p.drawPixmap(0, y, rowPicture(i, *progs));
            }
        }
        p.end();
        g->syncPulse();
    }

private:
    static constexpr int CACHED_ROWS = 48;  // about 20 MB at 1080p: three screens of rows

    const QPixmap &rowPicture(int i, const QList<Programme> &progs)
    {
        const EpgGuide *g = m_g;
        const int w = width();
        const bool hovered = i == g->m_hoverRow;
        double dpr = devicePixelRatioF();
        if (dpr == 0)
            dpr = 1.0;
        const auto [a, b] = g->rowPair(i);
        const QString key = QStringLiteral("%1|%2:%3|%4|%5|%6|%7|%8|%9")
                                .arg(i)
                                .arg(reinterpret_cast<quintptr>(progs.constData()))
                                .arg(progs.size())
                                .arg(hovered ? 1 : 0)
                                .arg(hovered ? reinterpret_cast<quintptr>(m_hoverProg) : 0)
                                .arg(g->m_now)
                                .arg(g->m_windowStart)
                                .arg(w)
                                .arg(dpr)
                            + QStringLiteral("|%1|%2|%3")
                                  .arg(progs.isEmpty() ? g->m_gridSa->horizontalScrollBar()->value() : 0)
                                  .arg(a.rgba())
                                  .arg(b.rgba());
        for (auto it = m_rows.begin(); it != m_rows.end(); ++it) {
            if (it->key == key) {
                m_rows.splice(m_rows.end(), m_rows, it);  // the most recently used, last
                return m_rows.back().picture;
            }
        }
        QPixmap picture(static_cast<int>(std::lrint(w * dpr)), static_cast<int>(std::lrint(ROW_STRIDE * dpr)));
        picture.setDevicePixelRatio(dpr);
        picture.fill(Qt::transparent);
        QPainter painter(&picture);
        painter.setRenderHint(QPainter::Antialiasing, true);
        paintRow(painter, i, 0, &progs);
        painter.end();
        m_rows.push_back({key, picture, progs});  // holding progs keeps its buffer from being recycled for another list
        if (static_cast<int>(m_rows.size()) > CACHED_ROWS)
            m_rows.pop_front();
        return m_rows.back().picture;
    }

    // Row i and the gap under it, at y. progs: its programmes (empty: no guide data), nullptr while they're loading.
    void paintRow(QPainter &p, int i, int y, const QList<Programme> *progs)
    {
        EpgGuide *g = m_g;
        const Fonts &f = g->m_fonts;
        const qint64 now = g->m_now;
        const int w = width();


        // The now-line runs behind the blocks: it shows through the on-air block's colour, the past ones and the gaps, and hides behind
        // what's still to come.
        const double nx = g->xFor(static_cast<double>(now));
        if (0 <= nx && nx <= w)
            p.fillRect(QRectF(nx - 1, y, 2, ROW_STRIDE), QColor(theme::LIVE));

        if (!progs) {
            paintSkeleton(p, y, w, 0.5 + 0.5 * std::sin(static_cast<double>(monotonicMs()) / 1000.0 * 4.2));
            return;
        }
        if (progs->isEmpty()) {
            paintNoData(p, y, w);
            return;
        }
        // On air: the channel's two colours, stronger for what's playing, with the part already shown a shade lighter. Still to come: a
        // dark card. Over: just an outline.
        const bool playing = g->m_currentId == g->m_channels.at(i).id;
        const auto [a, b] = g->rowPair(i);
        for (const Programme &prog : *progs) {
            const double x1 = g->xFor(static_cast<double>(prog.start));
            const double x2 = g->xFor(static_cast<double>(prog.end));
            if (x2 <= 0 || x1 >= w)
                continue;
            const double x1c = std::max(0.0, x1);
            const QRectF rect(x1c, y + BLOCK_TOP, std::max(6.0, (x2 - x1c) - BLOCK_GAP), BLOCK_H);
            QPainterPath path;
            path.addRoundedRect(rect, 12, 12);
            const bool onAir = prog.start <= now && now < prog.end;
            const bool past = prog.end <= now;
            const bool hovered = &prog == m_hoverProg;
            QColor border;
            if (onAir) {
                QLinearGradient fill(rect.topLeft(), rect.topRight());
                fill.setColorAt(0, alphaF(a, playing ? 0.75 : 0.5));
                fill.setColorAt(1, alphaF(b, playing ? 0.5 : 0.3));
                p.fillPath(path, fill);
                p.save();
                p.setClipPath(path);
                p.fillRect(QRectF(rect.x(), rect.y(), std::max(0.0, nx - rect.x()), BLOCK_H), QColor(255, 255, 255, 36));
                p.restore();
                border = hovered ? QColor(255, 255, 255, 128) : alphaF(a, 0.6);
            } else if (past) {
                border = QColor(255, 255, 255, hovered ? 51 : 15);
            } else {
                p.fillPath(path, hovered ? QColor(0x1A, 0x1C, 0x21) : QColor(0x0F, 0x10, 0x14));
                border = QColor(255, 255, 255, hovered ? 51 : 18);
            }
            QPainterPath edge;
            edge.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 11.5, 11.5);
            p.strokePath(edge, QPen(border, 1));
            if (rect.width() < 34)
                continue;  // a sliver: no room for text
            const QFontMetrics &tfm = onAir ? f.titleAirFm : f.titleFm;
            const double top = rect.y() + (BLOCK_H - (tfm.height() + 3 + f.timeFm.height())) / 2.0;
            p.save();
            p.setClipRect(rect.adjusted(1, 1, -1, -1));
            p.setPen(onAir ? QColor(Qt::white) : past ? QColor(0x5E, 0x62, 0x6A) : QColor(hovered ? theme::TEXT_HI : QStringLiteral("#D3D6DB")));
            p.setFont(onAir ? f.titleAir : f.title);
            p.drawText(QPointF(rect.x() + 14, top + tfm.ascent()), tfm.elidedText(g->progTitle(prog), Qt::ElideRight, static_cast<int>(rect.width()) - 28));
            p.setPen(onAir ? QColor(255, 255, 255, 204) : past ? QColor(0x4A, 0x4E, 0x56) : QColor(theme::TEXT_FAINT));
            p.setFont(f.time);
            p.drawText(QPointF(rect.x() + 14, top + tfm.height() + 3 + f.timeFm.ascent()), QStringLiteral("%1 – %2").arg(hhmm(prog.start), hhmm(prog.end)));
            p.restore();
        }
    }

    static qint64 monotonicMs()
    {
        static QElapsedTimer clock = [] {
            QElapsedTimer t;
            t.start();
            return t;
        }();
        return clock.elapsed();
    }

    // A loading row: four dark placeholder blocks across the timeline, breathing.
    void paintSkeleton(QPainter &p, int y, int w, double pulse)
    {
        static constexpr double parts[] = {2.0, 3.0, 1.5, 2.5};
        const double unit = (w - 3 * BLOCK_GAP) / 9.0;
        QColor fill(0x12, 0x13, 0x18);
        fill.setAlphaF(static_cast<float>(0.55 + 0.45 * pulse));
        double x = 0;
        for (double part : parts) {
            QPainterPath path;
            path.addRoundedRect(QRectF(x, y + BLOCK_TOP, part * unit, BLOCK_H), 12, 12);
            p.fillPath(path, fill);
            x += part * unit + BLOCK_GAP;
        }
    }

    // A channel without guide data: one quiet full-width block whose label stays in view however far the timeline is scrolled.
    void paintNoData(QPainter &p, int y, int w)
    {
        const QRectF rect(0, y + BLOCK_TOP, w - BLOCK_GAP, BLOCK_H);
        QPainterPath path;
        path.addRoundedRect(rect, 12, 12);
        p.fillPath(path, Qt::black);
        QPen dash(QColor(255, 255, 255, 46), 1);
        dash.setDashPattern({3, 3});
        QPainterPath edge;
        edge.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 11.5, 11.5);
        p.strokePath(edge, dash);
        const Fonts &f = m_g->m_fonts;
        p.setPen(QColor(theme::TEXT_DIM));
        p.setFont(f.note);
        const int x = std::max(static_cast<int>(rect.x()) + 18, m_g->m_gridSa->horizontalScrollBar()->value() + 18);
        p.drawText(QPointF(x, rect.y() + (BLOCK_H - f.noteFm.height()) / 2.0 + f.noteFm.ascent()), QStringLiteral("No guide data for this channel"));
    }

    struct CachedRow {
        QString key;
        QPixmap picture;
        QList<Programme> progs;
    };
    EpgGuide *m_g;
    std::optional<Hit> m_press;
    const Programme *m_hoverProg = nullptr;
    std::list<CachedRow> m_rows;
};

// The programme detail popover, for future and past programmes.
class DetailCard : public QFrame {
public:
    explicit DetailCard(QWidget *parent) : QFrame(parent, Qt::Popup | Qt::FramelessWindowHint)
    {
        setObjectName(QStringLiteral("EpgPopup"));
        setAttribute(Qt::WA_StyledBackground, true);
        setFixedWidth(340);
        perf_trace::hide(this);  // a hidden test run shows nothing on the user's screen
        auto *lay = new QVBoxLayout(this);
        lay->setContentsMargins(18, 16, 18, 16);
        lay->setSpacing(6);
        m_channel = new QLabel(QString());
        m_channel->setObjectName(QStringLiteral("EpgPopupChannel"));
        m_channel->setFont(theme::mono(10, QFont::Bold));
        theme::track(m_channel, 1);
        m_title = new QLabel(QString());
        m_title->setObjectName(QStringLiteral("EpgPopupTitle"));
        m_title->setWordWrap(true);
        m_time = new QLabel(QString());
        m_time->setObjectName(QStringLiteral("EpgPopupTime"));
        m_time->setFont(theme::mono(11, QFont::Medium));
        m_when = new QLabel(QString());
        m_when->setObjectName(QStringLiteral("EpgPopupWhen"));
        m_when->setFont(theme::mono(10, QFont::Bold));
        m_desc = new QLabel(QString());
        m_desc->setObjectName(QStringLiteral("EpgPopupDesc"));
        m_desc->setWordWrap(true);
        auto *btn = new QPushButton(QStringLiteral("  Watch channel"));
        btn->setObjectName(QStringLiteral("EpgPopupWatch"));
        btn->setIcon(icons::navIcon(QStringLiteral("live"), theme::WHITE, 14));
        btn->setIconSize(QSize(14, 14));
        btn->setCursor(Qt::PointingHandCursor);
        connect(btn, &QPushButton::clicked, this, [this] {
            if (onWatch)
                onWatch();
        });
        lay->addWidget(m_channel);
        lay->addWidget(m_title);
        lay->addWidget(m_time);
        lay->addWidget(m_when);
        lay->addWidget(m_desc);
        lay->addSpacing(6);
        lay->addWidget(btn, 0, Qt::AlignLeft);
    }
    std::function<void()> onWatch;

    void showFor(const QString &channel, const Programme &prog, const QPoint &pos)
    {
        m_channel->setText(channel.toUpper());
        const QString title = textfmt::cleanName(prog.title);
        m_title->setText(title.isEmpty() ? QStringLiteral("Untitled") : title);
        const qint64 mins = std::max<qint64>(0, floorDiv(prog.end - prog.start, 60));
        const double now = wallTime();
        QString when;
        if (prog.end <= now) {
            when = QStringLiteral("Ended");
        } else {
            const qint64 left = static_cast<qint64>(std::floor((static_cast<double>(prog.start) - now) / 60.0));
            when = left >= 60 ? QStringLiteral("Starts in %1h %2m").arg(floorDiv(left, 60)).arg(pyMod(left, 60), 2, 10, QLatin1Char('0'))
                              : QStringLiteral("Starts in %1 min").arg(std::max<qint64>(1, left));
        }
        m_time->setText(QStringLiteral("%1 – %2  ·  %3 min").arg(hhmm(prog.start), hhmm(prog.end)).arg(mins));
        m_when->setText(when.toUpper());
        const QString desc = textfmt::cleanName(prog.description);
        m_desc->setText(desc);
        m_desc->setVisible(!desc.isEmpty());
        adjustSize();
        int x = pos.x() + 12;
        int y = pos.y() + 12;
        if (QScreen *s = screen()) {
            const QRect avail = s->availableGeometry();
            x = std::min(x, avail.right() - width() - 8);
            y = std::min(y, avail.bottom() - height() - 8);
        }
        move(x, y);
        show();
    }

private:
    QLabel *m_channel;
    QLabel *m_title;
    QLabel *m_time;
    QLabel *m_when;
    QLabel *m_desc;
};

}  // namespace epg

using epg::ColumnCanvas;
using epg::GridCanvas;
using epg::RulerCanvas;

EpgGuide::EpgGuide(QWidget *parent) : QWidget(parent), m_ppm(PX_PER_MIN), m_windowStart(windowStart()), m_now(static_cast<qint64>(wallTime()))
{
    setObjectName(QStringLiteral("DashContent"));
    m_ruler = new RulerCanvas(this);
    m_column = new ColumnCanvas(this);
    m_grid = new GridCanvas(this);

    m_rulerSa = frozenScroll(m_ruler);
    m_rulerSa->setFixedHeight(RULER_H);
    m_colSa = frozenScroll(m_column);
    m_colSa->setFixedWidth(COL_W);
    m_gridSa = new QScrollArea;
    m_gridSa->setObjectName(QStringLiteral("EpgScroll"));
    m_gridSa->setWidgetResizable(false);
    m_gridSa->setFrameShape(QFrame::NoFrame);
    m_gridSa->setWidget(m_grid);
    m_gridSa->setFocusPolicy(Qt::NoFocus);  // layout only, never a Tab stop
    m_gridSa->setVerticalScrollBar(new SolidScrollBar(theme::APP_BG, m_gridSa));
    m_gridSa->viewport()->installEventFilter(this);
    // Wheel notches glide. A wheel over the channel column is handed to the grid, so one controller drives both panes.
    motion::installSmoothScroll(m_gridSa);
    m_colSa->viewport()->installEventFilter(this);

    // The page header: the display title over the date and channel count, then, at its foot, the list chip and the Earlier / Now / Later
    // keys. The provider's EPG has no date-scoped query, so the keys page the 3.5 h window by an hour and "Now" jumps back to the on-air
    // slot, all dimmed when the whole window already fits. The keys keep a RING around their faces, so the gaps are the design's less two
    // rings, and the text column ends a ring lower so the faces' feet line up with the subtitle's.
    auto *title = new home::FitTitle(44, 72, 700, 78, -0.025, 66.0 / 72.0);
    title->setObjectName(QStringLiteral("EpgTitle"));
    title->setText(QStringLiteral("TV Guide"));
    m_title = title;
    m_subtitle = new QLabel(QString());
    m_subtitle->setObjectName(QStringLiteral("EpgSubtitle"));
    m_subtitle->setTextFormat(Qt::RichText);
    m_subtitle->setFont(theme::font(15, 400, 100, true));
    auto *headText = new QVBoxLayout;
    headText->setContentsMargins(0, 0, 0, ambient::FaceButton::RING);
    headText->setSpacing(0);
    headText->addWidget(title);
    headText->addSpacing(std::max(0, 10 - title->overhang()));
    headText->addWidget(m_subtitle);

    auto *list = new ambient::FaceButton(QStringLiteral("filter"), QStringLiteral("All channels"), 44);
    list->setObjectName(QStringLiteral("EpgListKey"));
    list->setGlyph(18);
    list->setTextPx(14);
    list->setAfterIcon(QStringLiteral("chevron_down"), 14);
    list->setToolTip(QStringLiteral("Channels from the list you're browsing in Live TV"));
    connect(list, &QAbstractButton::clicked, this, &EpgGuide::listRequested);
    m_filterChip = list;

    m_nowPill = new ambient::FaceButton(QString(), QStringLiteral("Now --:--"), 44);
    m_nowPill->setObjectName(QStringLiteral("EpgNowKey"));
    m_nowPill->setTextPx(14);
    m_nowPill->setLiveDot(true);
    m_nowPill->setToolTip(QStringLiteral("Jump to what's on now"));
    connect(m_nowPill, &QAbstractButton::clicked, this, [this] { scrollToNow(); });
    m_dayPrev = navBtn(QStringLiteral("chevron_left"), QStringLiteral("Earlier"));
    connect(m_dayPrev, &QAbstractButton::clicked, this, [this] { page(-1); });
    m_dayNext = navBtn(QStringLiteral("chevron"), QStringLiteral("Later"));
    connect(m_dayNext, &QAbstractButton::clicked, this, [this] { page(1); });

    constexpr int ring2 = 2 * ambient::FaceButton::RING;
    auto *header = new QHBoxLayout;
    header->setContentsMargins(0, 0, 0, 0);
    header->setSpacing(0);
    header->addLayout(headText, 1);
    header->addSpacing(12 - ambient::FaceButton::RING);
    header->addWidget(m_filterChip, 0, Qt::AlignBottom);
    header->addSpacing(36 - ring2);
    header->addWidget(m_dayPrev, 0, Qt::AlignBottom);
    header->addSpacing(12 - ring2);
    header->addWidget(m_nowPill, 0, Qt::AlignBottom);
    header->addSpacing(12 - ring2);
    header->addWidget(m_dayNext, 0, Qt::AlignBottom);

    // The empty state, no channels yet, in place of the grid body.
    m_empty = new QLabel(QStringLiteral("Loading channels…"));
    m_empty->setObjectName(QStringLiteral("EpgEmpty"));
    m_empty->setAlignment(Qt::AlignCenter);

    m_body = new QWidget;
    auto *grid = new QGridLayout(m_body);
    grid->setContentsMargins(0, 0, ambient::FaceButton::RING, 0);  // the page's right margin is a ring short, for the keys' faces
    grid->setHorizontalSpacing(COL_SPACE);
    grid->setVerticalSpacing(0);
    grid->addWidget(m_rulerSa, 0, 1);
    grid->addWidget(m_colSa, 1, 0);
    grid->addWidget(m_gridSa, 1, 1);

    auto *outer = new QVBoxLayout(this);
    outer->setContentsMargins(theme::PAGE_GUTTER, theme::PAGE_TOP, theme::PAGE_GUTTER - ambient::FaceButton::RING, 0);
    outer->setSpacing(0);
    outer->addLayout(header);
    outer->addSpacing(HEAD_GAP - ambient::FaceButton::RING);
    outer->addWidget(m_body, 1);
    outer->addWidget(m_empty, 1);
    m_body->hide();
    refreshHeader();

    // The frozen panes follow the grid and drive it back.
    QScrollBar *hbar = m_gridSa->horizontalScrollBar();
    QScrollBar *rbar = m_rulerSa->horizontalScrollBar();
    connect(hbar, &QScrollBar::valueChanged, rbar, &QScrollBar::setValue);
    connect(rbar, &QScrollBar::valueChanged, hbar, &QScrollBar::setValue);
    connect(hbar, &QScrollBar::rangeChanged, this, [this] { syncNav(); });
    connect(hbar, &QScrollBar::valueChanged, this, [this] { syncNav(); });
    connect(hbar, &QScrollBar::valueChanged, m_grid, qOverload<>(&QWidget::update));  // the labels of rows without data follow the view
    QScrollBar *vbar = m_gridSa->verticalScrollBar();
    QScrollBar *cbar = m_colSa->verticalScrollBar();
    connect(vbar, &QScrollBar::valueChanged, cbar, &QScrollBar::setValue);
    connect(cbar, &QScrollBar::valueChanged, vbar, &QScrollBar::setValue);
    connect(vbar, &QScrollBar::valueChanged, this, [this] { onVerticalScroll(); });
    // The glow is fixed to the window, so a scroll repaints what moved instead of moving its pixels.
    connect(vbar, &QScrollBar::valueChanged, m_grid, qOverload<>(&QWidget::update));
    connect(vbar, &QScrollBar::valueChanged, m_column, qOverload<>(&QWidget::update));
    connect(hbar, &QScrollBar::valueChanged, m_ruler, qOverload<>(&QWidget::update));

    m_tick = new QTimer(this);
    m_tick->setInterval(30000);
    connect(m_tick, &QTimer::timeout, this, &EpgGuide::onTick);
    m_pulse = new QTimer(this);
    m_pulse->setInterval(PULSE_MS);
    connect(m_pulse, &QTimer::timeout, this, &EpgGuide::pulseLoadingRows);

    // The room behind every pane: a new glow, or new colours, repaint them, the cached rows included.
    const auto roomMoved = [this] {
        m_grid->update();
        m_column->update();
        m_ruler->update();
    };
    connect(&ambient::room(), &ambient::Room::glowChanged, this, roomMoved);
    connect(&ambient::room(), &ambient::Room::changed, this, roomMoved);
}

QAbstractButton *EpgGuide::navBtn(const QString &icon, const QString &tip)
{
    auto *b = new ambient::FaceButton(icon, 44);
    b->setObjectName(QStringLiteral("EpgNavKey"));
    b->setGlyph(20);
    b->setToolTip(tip);
    return b;
}

double EpgGuide::xFor(double ts) const
{
    return (ts - static_cast<double>(m_windowStart)) / 60 * m_ppm;
}

QRect EpgGuide::rowRect(int row, int width)
{
    return QRect(0, row * ROW_STRIDE, width, ROW_H);
}

// A row's two colours: the room's for what's playing, else the channel's own, from its logo or its name.
std::pair<QColor, QColor> EpgGuide::rowPair(int row) const
{
    const Stream &ch = m_channels.at(row);
    if (m_currentId == ch.id)
        return {ambient::room().a(), ambient::room().b()};
    return ambient::channelPair(m_names.at(row), logoFor(ch));
}

// Sizes the canvases: the timeline widens to fill the pane, never narrower than PX_PER_MIN, and each frozen pane is padded by the grid's
// scrollbar thickness so both scroll to the same maximum.
void EpgGuide::relayout()
{
    const int vw = m_gridSa->viewport()->width();
    int tw;
    if (vw >= TIMELINE_W) {
        m_ppm = static_cast<double>(vw) / TOTAL_MIN;  // exactly fills: no 1px scroll
        tw = vw;
    } else {
        m_ppm = PX_PER_MIN;
        tw = TIMELINE_W;
    }
    const int rowsH = std::max<int>(1, static_cast<int>(m_channels.size())) * ROW_STRIDE - ROW_GAP;
    const int padW = std::max(0, m_gridSa->width() - vw);
    const int padH = std::max(0, m_gridSa->height() - m_gridSa->viewport()->height());
    if (m_grid->size() != QSize(tw, rowsH))
        m_grid->setFixedSize(tw, rowsH);
    m_ruler->setFixedSize(tw + padW, RULER_H);
    m_column->setFixedSize(COL_W, rowsH + padH);
    m_ruler->update();
    m_grid->update();
}

void EpgGuide::resizeEvent(QResizeEvent *event)
{
    QWidget::resizeEvent(event);
    relayout();
}

bool EpgGuide::eventFilter(QObject *watched, QEvent *event)
{
    if (event->type() == QEvent::Wheel && watched == m_colSa->viewport()) {
        QApplication::sendEvent(m_gridSa->viewport(), event);
        return true;
    }
    if (watched == m_gridSa->viewport() && event->type() == QEvent::Resize) {
        QTimer::singleShot(0, this, &EpgGuide::relayout);
        if (isVisible())  // a taller viewport reveals rows not asked for yet
            QTimer::singleShot(0, this, &EpgGuide::requestVisible);
    }
    return QWidget::eventFilter(watched, event);
}

void EpgGuide::refreshHeader()
{
    const QDateTime now = appclock::nowLocal();
    const QString date = QLocale(QLocale::English).toString(now, QStringLiteral("dddd, d MMMM"));
    const qsizetype count = m_channels.size();
    if (count)
        m_subtitle->setText(QStringLiteral("%1 · showing <span style=\"color:%2\">%3</span> channel%4")
                                .arg(date.toHtmlEscaped(), theme::TEXT_HI)
                                .arg(count)
                                .arg(count != 1 ? QStringLiteral("s") : QString()));
    else
        m_subtitle->setText(date.toHtmlEscaped());
    m_nowPill->setText(QStringLiteral("Now ") + now.toString(QStringLiteral("HH:mm")));
}

void EpgGuide::syncNav()
{
    QScrollBar *bar = m_gridSa->horizontalScrollBar();
    const bool scrollable = bar->maximum() > 0;
    m_dayPrev->setEnabled(scrollable && bar->value() > 0);
    m_dayNext->setEnabled(scrollable && bar->value() < bar->maximum());
    m_nowPill->setEnabled(scrollable);
}

void EpgGuide::page(int step)
{
    QScrollBar *bar = m_gridSa->horizontalScrollBar();
    bar->setValue(bar->value() + static_cast<int>(step * 60 * m_ppm));
}

void EpgGuide::scrollToNow()
{
    // The on-air slot a little in from the left edge.
    const double x = xFor(wallTime()) - 20 * m_ppm;
    m_gridSa->horizontalScrollBar()->setValue(std::max(0, static_cast<int>(x)));
}

void EpgGuide::setChannels(const QList<Stream> &channels)
{
    bool same = channels.size() == m_channels.size();
    for (qsizetype i = 0; same && i < channels.size(); ++i)
        same = channels.at(i).id == m_channels.at(i).id;
    m_channels = channels;
    m_names.clear();
    for (const Stream &c : channels)
        m_names.append(textfmt::cleanName(c.name));
    m_now = static_cast<qint64>(wallTime());
    m_windowStart = windowStart();
    // Keep guide data for channels still listed, so reopening the guide doesn't refetch everything; drop the rest, and empty results
    // (a failed or blank fetch), so reopening the guide retries them.
    QSet<qint64> keep;
    for (const Stream &c : channels)
        keep.insert(c.id);
    for (auto it = m_programmes.begin(); it != m_programmes.end();)
        it = keep.contains(it.key()) && !it->isEmpty() ? std::next(it) : m_programmes.erase(it);
    for (auto it = m_requested.begin(); it != m_requested.end();)
        it = m_programmes.contains(it.key()) ? std::next(it) : m_requested.erase(it);
    m_hoverRow = -1;
    closeDetails();
    m_body->setVisible(!channels.isEmpty());
    m_empty->setVisible(channels.isEmpty());
    relayout();
    refreshHeader();
    m_column->update();
    if (!same)
        m_gridSa->verticalScrollBar()->setValue(0);
    QTimer::singleShot(0, this, &EpgGuide::requestVisible);
}

void EpgGuide::setProgrammes(qint64 streamId, const QList<Programme> &programmes)
{
    QList<Programme> sorted = programmes;
    std::stable_sort(sorted.begin(), sorted.end(), [](const Programme &a, const Programme &b) { return a.start < b.start; });
    m_programmes.insert(streamId, sorted);
    if (!m_requested.contains(streamId))
        m_requested.insert(streamId, wallTime());
    for (qsizetype row = 0; row < m_channels.size(); ++row) {
        if (m_channels.at(row).id == streamId) {
            m_grid->update(rowRect(static_cast<int>(row), m_grid->width()));
            m_column->update(rowRect(static_cast<int>(row), COL_W));
            break;
        }
    }
}

void EpgGuide::setLogoSource(LogoLookup lookup, LogoRequest request)
{
    m_logoLookup = std::move(lookup);
    m_logoRequest = std::move(request);
}

QPixmap EpgGuide::logoFor(const Stream &channel) const
{
    if (channel.icon.isEmpty() || !m_logoLookup)
        return {};
    return m_logoLookup(channel.icon);
}

void EpgGuide::logoArrived(const QString &url)
{
    const auto [first, last] = visibleRows();
    for (int row = first; row <= last; ++row)
        if (m_channels.at(row).icon == url)
            m_column->update(rowRect(row, COL_W));
}

std::pair<int, int> EpgGuide::visibleRows() const
{
    if (m_channels.isEmpty())
        return {0, -1};
    const int top = m_gridSa->verticalScrollBar()->value();
    const int height = m_gridSa->viewport()->height();
    const int first = std::max(0, static_cast<int>(floorDiv(top, ROW_STRIDE)));
    const int last = std::min(static_cast<int>(m_channels.size()) - 1, static_cast<int>(floorDiv(top + height, ROW_STRIDE)) + 1);
    return {first, last};
}

void EpgGuide::setCurrent(std::optional<qint64> streamId)
{
    if (streamId != m_currentId) {
        m_currentId = streamId;
        m_column->update();
    }
}

QString EpgGuide::progTitle(const Programme &prog) const
{
    const QString title = textfmt::cleanName(prog.title);
    return title.isEmpty() ? QStringLiteral("Untitled") : title;
}

QString EpgGuide::nowTitle(qint64 streamId) const
{
    const auto found = m_programmes.constFind(streamId);
    if (found == m_programmes.constEnd())
        return {};
    for (const Programme &prog : *found)
        if (prog.start <= m_now && m_now < prog.end)
            return progTitle(prog);
    return {};
}

bool EpgGuide::isStale(qint64 streamId) const
{
    const auto found = m_requested.constFind(streamId);
    return found != m_requested.constEnd() && wallTime() - *found > STALE_S;
}

const QList<Programme> *EpgGuide::rowProgrammes(int row) const
{
    const qint64 streamId = m_channels.at(row).id;
    const auto found = m_programmes.constFind(streamId);
    if (found != m_programmes.constEnd())
        return &*found;
    return isStale(streamId) ? &NO_PROGRAMMES : nullptr;
}

void EpgGuide::tuneRow(int row)
{
    if (row >= 0 && row < m_channels.size())
        emit channelChosen(m_channels.at(row));
}

void EpgGuide::setHover(int row)
{
    if (row == m_hoverRow)
        return;
    for (int r : {m_hoverRow, row}) {
        if (r >= 0) {
            m_grid->update(rowRect(r, m_grid->width()));
            m_column->update(rowRect(r, COL_W));
        }
    }
    m_hoverRow = row;
}

void EpgGuide::showDetails(int row, const Programme &prog, const QPoint &globalPos)
{
    if (!m_details) {
        m_details = new epg::DetailCard(this);
        m_details->onWatch = [this] { onDetailsWatch(); };
    }
    m_detailsRow = row;
    m_details->showFor(m_names.at(row), prog, globalPos);
}

void EpgGuide::closeDetails()
{
    if (m_details && m_details->isVisible())
        m_details->hide();
}

void EpgGuide::onDetailsWatch()
{
    closeDetails();
    tuneRow(m_detailsRow);
}

QList<int> EpgGuide::loadingRows() const
{
    QList<int> rows;
    const auto [first, last] = visibleRows();
    for (int row = first; row <= last; ++row)
        if (!rowProgrammes(row))
            rows.append(row);
    return rows;
}

void EpgGuide::syncPulse()
{
    if (isVisible() && !loadingRows().isEmpty()) {
        if (!m_pulse->isActive())
            m_pulse->start();
    } else if (m_pulse->isActive()) {
        m_pulse->stop();
    }
}

void EpgGuide::pulseLoadingRows()
{
    const QList<int> rows = loadingRows();
    for (int row : rows)
        m_grid->update(rowRect(row, m_grid->width()));
}

void EpgGuide::onVerticalScroll()
{
    const std::pair<int, int> rows = visibleRows();
    if (rows != m_rowsAsked) {
        m_rowsAsked = rows;
        requestVisible();
    }
}

// The EPG, and logos, for the rows on screen only.
void EpgGuide::requestVisible()
{
    const double now = wallTime();
    const auto [first, last] = visibleRows();
    for (int i = first; i <= last; ++i) {
        const Stream &ch = m_channels.at(i);
        if (!m_requested.contains(ch.id)) {
            m_requested.insert(ch.id, now);
            emit epgRequested(ch.id);
        }
        if (!ch.icon.isEmpty() && m_logoRequest && m_logoLookup && m_logoLookup(ch.icon).isNull())
            m_logoRequest(ch.icon);  // the host drops repeats and known failures
    }
}

void EpgGuide::onTick()
{
    m_now = static_cast<qint64>(wallTime());
    // Roll the window forward once "now" drifts past its back margin.
    const qint64 ws = windowStart();
    if (ws != m_windowStart)
        m_windowStart = ws;
    refreshHeader();
    m_grid->update();
    m_ruler->update();
    m_column->update();
}

void EpgGuide::showEvent(QShowEvent *event)
{
    QWidget::showEvent(event);
    m_tick->start();
    onTick();
    QTimer::singleShot(0, this, &EpgGuide::relayout);
    QTimer::singleShot(0, this, &EpgGuide::requestVisible);
}

void EpgGuide::hideEvent(QHideEvent *event)
{
    QWidget::hideEvent(event);
    m_tick->stop();
    m_pulse->stop();
    closeDetails();
}
