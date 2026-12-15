#include "ui/video_container.h"

#include "appclock.h"
#include "logging.h"
#include "player/controller.h"
#include "player/gl_widget.h"
#include "ui/ambient.h"
#include "ui/icons.h"
#include "ui/live_browser.h"
#include "ui/textfmt.h"
#include "ui/theme.h"

#include <QCursor>
#include <QEvent>
#include <QHBoxLayout>
#include <QLayout>
#include <QLinearGradient>
#include <QMenu>
#include <QMouseEvent>
#include <QPainter>
#include <QPainterPath>
#include <QPen>
#include <QPixmap>
#include <QProgressBar>
#include <QRadialGradient>
#include <QSlider>
#include <QSpacerItem>
#include <QStyle>
#include <QStyleOption>
#include <QTime>
#include <QVBoxLayout>

#include <windows.h>

#include <cmath>
#include <map>

namespace {

constexpr int kOsdHideMs = 3000;
constexpr int kStatsIntervalMs = 1000;
// Inset of the floating overlays (OSD bar, now-playing card, gear) from the video's edges; tighter when the video column is narrow.
constexpr int kEdge = 18;
constexpr int kEdgeFull = 32;  // the design's fullscreen inset
constexpr int kGlass = 158;    // the overlays' black glass: rgba(0,0,0,.62)
constexpr int kRing = ambient::FaceButton::RING;
constexpr int kEdgeTight = 10;
constexpr int kNameReserve = 110;  // room kept for the channel name before the next tier of controls drops

void repolish(QWidget *widget)
{
    widget->style()->unpolish(widget);
    widget->style()->polish(widget);
}

void invalidateLayouts(QWidget *widget)
{
    // Layouts cache their size hints until the next event-loop pass, and invalidating the top one leaves the nested rows' caches.
    const QList<QLayout *> layouts = widget->findChildren<QLayout *>();
    for (QLayout *layout : layouts)
        layout->invalidate();
    widget->layout()->invalidate();
}

void centerInParent(QWidget *widget, int dy = 0)
{
    const QWidget *parent = widget->parentWidget();
    if (parent)
        widget->move(qMax(0, (parent->width() - widget->width()) / 2), qMax(0, (parent->height() - widget->height()) / 2 + dy));
}

}  // namespace

// ---------------------------------------------------------------------------- ElidedLabel --- //
ElidedLabel::ElidedLabel(const QString &text, QWidget *parent) : QLabel(parent)
{
    setAlignment(Qt::AlignLeft | Qt::AlignAbsolute | Qt::AlignVCenter);
    setLayoutDirection(Qt::LeftToRight);
    setSizePolicy(QSizePolicy::Preferred, QSizePolicy::Preferred);
    setText(text);
}

void ElidedLabel::setText(const QString &text)
{
    if (text == m_full)
        return;
    m_full = text;
    QLabel::setText(text);  // keeps sizeHint and accessibility on the full text
    syncTooltip();
}

QSize ElidedLabel::minimumSizeHint() const
{
    return QSize(0, QLabel::minimumSizeHint().height());
}

void ElidedLabel::resizeEvent(QResizeEvent *event)
{
    syncTooltip();
    QLabel::resizeEvent(event);
}

void ElidedLabel::syncTooltip()
{
    const bool elided = fontMetrics().horizontalAdvance(m_full) > contentsRect().width();
    setToolTip(elided ? m_full : QString());
}

void ElidedLabel::paintEvent(QPaintEvent *)
{
    constexpr int kMinPaint = 28;  // below this, draw nothing rather than a lone "..."
    QPainter p(this);
    QStyleOption option;
    option.initFrom(this);
    style()->drawPrimitive(QStyle::PE_Widget, &option, &p, this);  // any QSS background or border
    const QRect rect = contentsRect();
    if (rect.width() >= kMinPaint && !m_full.isEmpty()) {
        const QString text = fontMetrics().elidedText(m_full, Qt::ElideRight, rect.width());
        style()->drawItemText(&p, rect, static_cast<int>(alignment()), palette(), isEnabled(), text, foregroundRole());
    }
}

// ------------------------------------------------------------------------------ FrameSync --- //
FrameSync::FrameSync(QWidget *owner, MpvGlWidget *video) : QObject(owner), m_video(video)
{
    m_timer.setSingleShot(true);
    m_timer.setInterval(40);
    connect(&m_timer, &QTimer::timeout, this, &FrameSync::run);
    connect(video, &QOpenGLWidget::frameSwapped, this, &FrameSync::onSwapped);
}

void FrameSync::callSoon(std::function<void()> fn)
{
    m_pending.append(std::move(fn));
    if (!m_timer.isActive())
        m_timer.start();
}

void FrameSync::onSwapped()
{
    if (!m_pending.isEmpty() && !m_video->framePending())
        run();
}

void FrameSync::run()
{
    m_timer.stop();
    const QList<std::function<void()>> pending = std::exchange(m_pending, {});
    for (const std::function<void()> &fn : pending)
        fn();
}

// ------------------------------------------------------------------------- OverlaySpinner --- //
OverlaySpinner::OverlaySpinner(int size, QWidget *parent) : QWidget(parent)
{
    setFixedSize(size, size);
    setAttribute(Qt::WA_TransparentForMouseEvents, true);
    m_timer.setInterval(16);
    connect(&m_timer, &QTimer::timeout, this, [this] {
        m_angle = (m_angle + 7) % 360;
        update();
    });
}

void OverlaySpinner::showEvent(QShowEvent *event)
{
    m_timer.start();
    QWidget::showEvent(event);
}

void OverlaySpinner::hideEvent(QHideEvent *event)
{
    m_timer.stop();
    QWidget::hideEvent(event);
}

void OverlaySpinner::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    ambient::paintSpinner(&p, QRectF(rect()), qMax(2.0, width() / 10.0), m_angle);
}

// ------------------------------------------------------------------------------ BufferBar --- //
BufferBar::BufferBar(QWidget *parent) : QWidget(parent)
{
    setFixedHeight(3);
    setAttribute(Qt::WA_TransparentForMouseEvents, true);
    connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
}

void BufferBar::setFraction(double fraction)
{
    fraction = qBound(0.0, fraction, 1.0);
    if (std::abs(fraction - m_fraction) > 0.01) {
        m_fraction = fraction;
        update();
    }
}

void BufferBar::paintEvent(QPaintEvent *)
{
    // Hangs from the bar's top edge: square on top, rounded underneath.
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    QPainterPath clip;
    const QRectF r(rect());
    clip.addRoundedRect(r.adjusted(0, -3, 0, 0), 3, 3);
    p.setClipPath(clip);
    p.fillRect(rect(), QColor(255, 255, 255, 31));
    const double fill = width() * m_fraction;
    if (fill > 0)
        p.fillRect(QRectF(0, 0, fill, height()), ambient::room().gradient(QRectF(0, 0, width(), height())));
}

// --------------------------------------------------------------------------------- OsdBar --- //
namespace {
ambient::FaceButton *osdKey(const QString &kind, int face, int glyph, const QString &tip, QWidget *parent)
{
    auto *key = new ambient::FaceButton(kind, face, parent);
    key->setGlyph(glyph);
    key->setToolTip(tip);
    return key;
}
}  // namespace

OsdBar::OsdBar(PlayerController *controller, QWidget *parent) : QWidget(parent), m_controller(controller)
{
    setObjectName(QStringLiteral("OsdBar"));
    setStyleSheet(theme::OSD_STYLE);

    // The channels Up and Down zap to, stacked left of play.
    m_keys = new QWidget(this);
    auto *keys = new QVBoxLayout(m_keys);
    keys->setContentsMargins(0, 0, 0, 0);
    keys->setSpacing(6);
    btnSkipBack = new ChannelKey(QStringLiteral("ch_prev"), m_keys);
    btnSkipForward = new ChannelKey(QStringLiteral("ch_next"), m_keys);
    for (ChannelKey *key : {btnSkipBack, btnSkipForward}) {
        key->setFixedSize(230, 31);
        key->setEnabled(false);  // until the host names the neighbours
        keys->addWidget(key);
    }
    btnSkipBack->setToolTip(QStringLiteral("Previous channel (↑)"));
    btnSkipForward->setToolTip(QStringLiteral("Next channel (↓)"));

    btnPause = osdKey(QStringLiteral("pause"), 64, 28, QStringLiteral("Play/Pause (Space)"), this);
    volume = new VolumePill(this);
    volume->setFixedSize(180, 46);
    btnMute = osdKey(QStringLiteral("volume"), 36, 16, QStringLiteral("Mute (M)"), this);

    // "~Ns behind", in the design's light blue.
    lblDelay = new QLabel(this);
    lblDelay->setObjectName(QStringLiteral("DelayLabel"));
    lblDelay->setFont(theme::font(14, 400, 100, true));
    lblDelay->setContentsMargins(8, 0, 0, 0);
    lblDelay->setToolTip(QStringLiteral("Approximate delay behind the live edge"));

    auto *lowLat = new ambient::FaceButton(QString(), QStringLiteral("Low latency"), 40, this);
    lowLat->setToggleDot(true);
    lowLat->setCheckable(true);
    lowLat->setTextPx(14);
    lowLat->setToolTip(QStringLiteral("Toggle buffering. OFF = deep cache (smooth, ~20s behind live). ON = close to live (jitter-vulnerable). Reloads the channel."));
    btnLowLat = lowLat;

    // The channel name, only while the now-playing card can't show it, with the picture's size beside it.
    lblChannel = new ElidedLabel(QString(), this);
    lblChannel->setObjectName(QStringLiteral("OsdChannelLabel"));
    lblChannel->setFont(theme::font(15, 700));
    lblRes = new QLabel(this);
    lblRes->setObjectName(QStringLiteral("OsdResLabel"));
    lblRes->setFont(theme::font(12, 500, 100, true));
    lblRes->hide();

    btnPip = osdKey(QStringLiteral("pip"), 50, 22, QStringLiteral("Picture-in-Picture: float a small, always-on-top window (P)"), this);
    btnFull = osdKey(QStringLiteral("fullscreen"), 50, 22, QStringLiteral("Fullscreen (F)"), this);

    bufferBar = new BufferBar(this);

    // The row. The faces keep RING px around them for the hover halo, so the gaps around them are that much narrower.
    m_row = new QHBoxLayout(this);
    m_row->setSpacing(12 - kRing);
    m_row->addWidget(m_keys);
    m_row->addWidget(btnPause);
    m_row->addWidget(btnMute);
    m_row->addWidget(volume);
    m_row->addWidget(lblDelay);
    m_row->addWidget(btnLowLat);
    m_row->addWidget(lblChannel, 1);
    m_row->addWidget(lblRes);
    m_row->addStretch(0);
    m_ends = new QHBoxLayout;
    m_ends->setContentsMargins(0, 0, 0, 0);
    m_ends->setSpacing(12 - 2 * kRing);
    m_ends->addWidget(btnPip);
    m_ends->addWidget(btnFull);
    m_row->addLayout(m_ends);

    // The OSD never takes keyboard focus: a focused key would swallow Space and arrow hotkeys meant for the player.
    for (QWidget *w : std::initializer_list<QWidget *>{btnPause, btnSkipBack, btnSkipForward, btnMute, volume, btnLowLat, btnPip, btnFull})
        w->setFocusPolicy(Qt::NoFocus);

    connect(btnPause, &QAbstractButton::clicked, this, [this] { refreshPause(m_controller->togglePause()); });
    connect(btnMute, &QAbstractButton::clicked, this, &OsdBar::toggleMute);
    connect(volume, &VolumePill::muteClicked, this, &OsdBar::toggleMute);
    connect(volume, &VolumePill::volumePicked, this, [this](int value) {
        m_controller->setVolume(value);
        if (value > 0 && m_controller->muted())
            m_controller->toggleMute();
        refreshMute(m_controller->muted());
        emit playerChanged();
    });
    connect(volume, &VolumePill::volumeNudged, this, [this](int delta) {
        if (delta > 0 && m_controller->muted())
            m_controller->toggleMute();
        m_controller->glideVolume(delta);
        refreshMute(m_controller->muted());
        emit playerChanged();
    });
    // The keys and the wheel glide through every level: show each as it lands.
    connect(m_controller, &PlayerController::volumeGlided, this, [this] { refreshMute(m_controller->muted()); });
    connect(btnLowLat, &QAbstractButton::toggled, this, [this](bool checked) {
        if (checked != m_controller->lowLatency()) {
            m_controller->setLowLatency(checked);
            emit playerChanged();
        }
    });
    connect(btnPip, &QAbstractButton::clicked, this, &OsdBar::pipRequested);
    connect(btnFull, &QAbstractButton::clicked, this, &OsdBar::fullscreenRequested);
    connect(btnSkipBack, &QAbstractButton::clicked, this, &OsdBar::skipBackRequested);
    connect(btnSkipForward, &QAbstractButton::clicked, this, &OsdBar::skipForwardRequested);

    applyMode();
    syncFromController();
}

void OsdBar::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(0, 0, 0, kGlass));
    const double radius = m_compact ? height() / 2.0 : std::min(30.0, height() / 2.0);
    p.drawRoundedRect(QRectF(rect()), radius, radius);
}

void OsdBar::toggleMute()
{
    refreshMute(m_controller->toggleMute());
    emit playerChanged();
}

void OsdBar::syncFromController()
{
    refreshMute(m_controller->muted());
    {
        const QSignalBlocker block(btnLowLat);
        refreshLowLat(m_controller->lowLatency());
    }
    refreshPause(m_controller->paused());
}

void OsdBar::setChannelName(const QString &name)
{
    m_channelName = name;
    lblChannel->setText(name);
    setResolution(std::nullopt);
    lblDelay->setText({});
    m_delayHasData = false;
    refit();
}

void OsdBar::setNeighbours(const QString &prevNumber, const QString &prevName, const QString &nextNumber, const QString &nextName)
{
    btnSkipBack->setChannel(prevNumber, prevName);
    btnSkipForward->setChannel(nextNumber, nextName);
    btnSkipBack->setEnabled(!prevName.isEmpty());
    btnSkipForward->setEnabled(!nextName.isEmpty());
}

void OsdBar::setFullscreenShown(bool on)
{
    btnFull->setIconKind(on ? QStringLiteral("fullscreen_exit") : QStringLiteral("fullscreen"));
    btnFull->setToolTip(on ? QStringLiteral("Leave fullscreen (F)") : QStringLiteral("Fullscreen (F)"));
}

void OsdBar::setResolution(const std::optional<std::pair<qint64, qint64>> &size)
{
    const QString text = size ? QStringLiteral("%1×%2").arg(size->first).arg(size->second) : QString();
    if (text != m_resText) {
        m_resText = text;
        lblRes->setText(text);
        refit();
    }
}

void OsdBar::setShownElsewhere(bool title, bool res)
{
    if (title != m_titleElsewhere || res != m_resElsewhere) {
        m_titleElsewhere = title;
        m_resElsewhere = res;
        refit();
    }
}

void OsdBar::updateLiveStats(const std::optional<std::pair<qint64, qint64>> &size, std::optional<double> behind)
{
    setResolution(size);
    const bool hasData = behind && *behind >= 1;
    lblDelay->setText(hasData ? QStringLiteral("~%1s behind").arg(QString::number(*behind, 'f', 0)) : QString());
    if (hasData != m_delayHasData) {
        m_delayHasData = hasData;
        refit();
    }
}

void OsdBar::setBuffer(double fraction)
{
    bufferBar->setFraction(fraction);
}

void OsdBar::applyMode()
{
    // The design's bar is 88 px with 20 px ends; PiP's is a pill hugging four smaller keys.
    if (m_compact) {
        // 480 wide: play 40, the rest 36, 10 apart, 10 in, a 54 px pill. At the 160 px minimum: 28 and 26, the pill hugging them.
        btnPause->setFace(m_tiny ? 28 : 40, m_tiny ? 13 : 18);
        for (ambient::FaceButton *key : {btnMute, btnPip, btnFull})
            key->setFace(m_tiny ? 26 : 36, m_tiny ? 12 : 16);
        const int in = m_tiny ? 0 : 10 - kRing;
        m_row->setContentsMargins(in, m_tiny ? 0 : 2, in, m_tiny ? 0 : 2);
        m_row->setSpacing(0);
        m_ends->setSpacing(0);
    } else {
        btnPause->setFace(64, 28);
        btnMute->setFace(40, 18);
        for (ambient::FaceButton *key : {btnPip, btnFull})
            key->setFace(50, 22);
        m_row->setContentsMargins(20, 7, 20 - kRing, 7);
        m_row->setSpacing(12 - kRing);
        m_ends->setSpacing(12 - 2 * kRing);
    }
    bufferBar->setVisible(!m_compact);
    refit();
    updateGeometry();
    update();
}

void OsdBar::setTiny(bool tiny)
{
    if (tiny == m_tiny)
        return;
    m_tiny = tiny;
    if (m_compact)
        applyMode();
}

void OsdBar::setCompact(bool compact)
{
    if (compact == m_compact)
        return;
    m_compact = compact;
    applyMode();
}

// Shows as many controls as the bar's real width allows. Everything's fixed-size except the channel name, so a too-narrow bar would
// squeeze the fixed keys on top of each other. Instead it drops whole groups, least useful first, until what's left fits with some room
// for the name: resolution, behind-live, name, low latency, the volume pill (a mute key stands in), the channel keys, PiP. Play/pause and
// fullscreen always stay. Compact (PiP) is play, mute, PiP and fullscreen.
void OsdBar::refit()
{
    const int sp = m_row->spacing();
    const QMargins m = m_row->contentsMargins();
    const int avail = width() - m.left() - m.right();
    struct Tier {
        const char *key;
        int extra;  // the width when shown, with the spacing the group adds to the row
        bool shown;
    };
    const int muteW = btnMute->sizeHint().width() + sp;
    Tier tiers[] = {
        {"res", lblRes->sizeHint().width() + sp, !m_resText.isEmpty() && !m_resElsewhere},
        {"delay", lblDelay->sizeHint().width() + sp, m_delayHasData},
        // The name goes early, and not at all while the now-playing card shows it.
        {"name", sp + kNameReserve, !m_titleElsewhere},
        {"lowlat", btnLowLat->sizeHint().width() + sp, true},
        {"vol", volume->width() + sp - muteW, true},  // dropping it brings the mute key
        {"keys", m_keys->sizeHint().width() + sp, true},
        {"pip", btnPip->sizeHint().width() + m_ends->spacing(), !m_sharing},
    };
    if (m_sharing)
        std::swap(tiers[4], tiers[5]);  // the channel keys go before the volume
    const auto tier = [&tiers](const char *key) -> Tier & {
        for (Tier &t : tiers)
            if (qstrcmp(t.key, key) == 0)
                return t;
        return tiers[0];
    };
    if (m_compact) {
        for (const char *key : {"res", "delay", "name", "lowlat", "vol", "keys"})
            tier(key).shown = false;
    }
    // Always present: play/pause, mute (or the volume pill, counted above as the difference) and fullscreen.
    const int base = btnPause->sizeHint().width() + sp + muteW + btnFull->sizeHint().width();
    const auto needed = [&] {
        int total = base;
        for (const Tier &t : tiers)
            if (t.shown)
                total += t.extra;
        return total;
    };
    if (!m_compact) {
        for (Tier &t : tiers) {
            if (avail <= 0 || needed() <= avail)
                break;
            t.shown = false;
        }
    }
    lblRes->setVisible(tier("res").shown);
    lblDelay->setVisible(tier("delay").shown);
    lblChannel->setVisible(tier("name").shown);
    btnLowLat->setVisible(tier("lowlat").shown);
    volume->setVisible(tier("vol").shown);
    btnMute->setVisible(!tier("vol").shown);
    m_keys->setVisible(tier("keys").shown);
    btnPip->setVisible(tier("pip").shown);
}

void OsdBar::setSharing(bool on)
{
    m_sharing = on;
    refit();
}

void OsdBar::refreshPause(bool paused)
{
    btnPause->setIconKind(paused ? QStringLiteral("play") : QStringLiteral("pause"));
}

void OsdBar::refreshMute(bool muted)
{
    btnMute->setIconKind(muted ? QStringLiteral("muted") : QStringLiteral("volume"));
    volume->setLevel(m_controller->volume(), muted);
}

void OsdBar::refreshLowLat(bool on)
{
    btnLowLat->setChecked(on);
}

void OsdBar::resizeEvent(QResizeEvent *event)
{
    refit();
    bufferBar->setGeometry(28, 0, qMax(0, width() - 56), bufferBar->height());
    QWidget::resizeEvent(event);
}

// --------------------------------------------------------------------------- ChannelLabel --- //
ChannelLabel::ChannelLabel(QWidget *parent) : QLabel(parent)
{
    setObjectName(QStringLiteral("ZapBanner"));
    setAlignment(Qt::AlignCenter);
    hide();
    m_timer.setSingleShot(true);
    connect(&m_timer, &QTimer::timeout, this, &QWidget::hide);
}

void ChannelLabel::setChannel(const QString &name, std::optional<qint64> number)
{
    if (name != m_name)
        m_logo = QPixmap();  // the old channel's logo must not carry over; the main window sends the new one
    m_name = name;
    m_number = number ? QString::number(*number) : QString();
    fit();
    update();
}

void ChannelLabel::setLogo(const QPixmap &logo)
{
    m_logo = logo;
    update();
}

void ChannelLabel::flash(const QString &text, int msec)
{
    if (text != m_name)
        setChannel(text, std::nullopt);
    fit();
    show();
    raise();
    reposition();
    m_timer.start(msec);
}

namespace {
constexpr int kChipH = 34;
QFont chipName() { return theme::font(14, 700); }
QFont chipNumber() { return theme::font(12.5, 400, 100.0, true); }
}  // namespace

void ChannelLabel::fit()
{
    // 4 in, the 26 px disc, 10, the name, 10, the number, 14 out: the design's chip.
    const int numberW = m_number.isEmpty() ? 0 : 10 + QFontMetrics(chipNumber()).horizontalAdvance(m_number);
    const int nameW = QFontMetrics(chipName()).horizontalAdvance(m_name);
    const int most = parentWidget() ? qMax(80, parentWidget()->width() - 2 * m_inset) : 400;
    setFixedSize(qMin(most, 4 + 26 + 10 + nameW + numberW + 14), kChipH);
}

void ChannelLabel::setInset(int px)
{
    m_inset = px;
    if (!isHidden()) {
        fit();
        reposition();
    }
}

void ChannelLabel::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(0, 0, 0, kGlass));
    p.drawRoundedRect(QRectF(rect()), kChipH / 2.0, kChipH / 2.0);
    p.drawPixmap(QPointF(4, 4), ambient::logoDisc(m_logo, m_name, 26, devicePixelRatioF()));
    const int numberW = m_number.isEmpty() ? 0 : QFontMetrics(chipNumber()).horizontalAdvance(m_number);
    const double nameRight = width() - 14 - (numberW ? numberW + 10 : 0);
    p.setFont(chipName());
    p.setPen(QColor(theme::TEXT_HI));
    const QRectF nameBox(40, 0, qMax(0.0, nameRight - 40), height());
    p.drawText(nameBox, Qt::AlignVCenter | Qt::AlignLeft, QFontMetrics(chipName()).elidedText(m_name, Qt::ElideRight, static_cast<int>(nameBox.width())));
    if (numberW) {
        p.setFont(chipNumber());
        p.setPen(QColor(0xC9, 0xCC, 0xD2));
        p.drawText(QRectF(nameRight + 10, 0, numberW + 1, height()), Qt::AlignVCenter | Qt::AlignLeft, m_number);
    }
}

void ChannelLabel::reposition()
{
    move(m_inset, m_inset);
}

// ---------------------------------------------------------------------------- StatusPanel --- //
StatusPanel::StatusPanel(QWidget *parent) : QFrame(parent)
{
    setObjectName(QStringLiteral("VideoStatusPanel"));
    setAttribute(Qt::WA_TransparentForMouseEvents, true);
    // The design's "Tuning in to…": a busy ring over one bold line, no card: the container dims the picture under it.
    m_spinner = new OverlaySpinner(30, this);
    m_label = new ElidedLabel(QString(), this);
    m_label->setObjectName(QStringLiteral("VideoStatusText"));
    m_label->setFont(theme::font(16, 700));
    m_label->setAlignment(Qt::AlignCenter);
    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(44, 30, 44, 30);
    layout->setSpacing(10);
    layout->addWidget(m_spinner, 0, Qt::AlignHCenter);
    layout->addWidget(m_label);
    hide();
}



void StatusPanel::setStatus(const QString &text, bool busy)
{
    m_label->setText(text);
    m_spinner->setVisible(busy);
    fit();
}

void StatusPanel::fit()
{
    const QWidget *parent = parentWidget();
    setMaximumWidth(parent ? qMax(160, qMin(560, parent->width() - 2 * kEdge)) : 560);
    adjustSize();
    centerInParent(this);
}

// ------------------------------------------------------------------------------ IdleState --- //
IdleState::IdleState(QWidget *parent) : QWidget(parent)
{
    setObjectName(QStringLiteral("VideoIdle"));
    setAttribute(Qt::WA_TransparentForMouseEvents, true);
    m_icon = new QLabel(this);
    m_icon->setObjectName(QStringLiteral("VideoIdleIcon"));
    m_icon->setFixedSize(60, 60);
    m_icon->setAlignment(Qt::AlignCenter);
    m_title = new QLabel(this);
    m_title->setObjectName(QStringLiteral("VideoIdleTitle"));
    m_title->setFont(theme::font(17, 700));
    m_title->setAlignment(Qt::AlignCenter);
    m_title->setWordWrap(true);
    m_hint = new QLabel(this);
    m_hint->setObjectName(QStringLiteral("VideoIdleHint"));
    m_hint->setFont(theme::font(13.5));
    m_hint->setAlignment(Qt::AlignCenter);
    m_hint->setWordWrap(true);
    m_textCol = new QWidget(this);
    auto *col = new QVBoxLayout(m_textCol);
    col->setContentsMargins(0, 0, 0, 0);
    col->setSpacing(10);
    col->addWidget(m_title, 0, Qt::AlignHCenter);
    col->addWidget(m_hint, 0, Qt::AlignHCenter);
    // The play mark and the glow take the room's colours.
    connect(&ambient::room(), &ambient::Room::changed, this, [this] {
        m_icon->setPixmap(ambient::iconDisc(QStringLiteral("play"), 60, 28, devicePixelRatioF()));
        update();
    });

    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(24, 24, 24, 24);
    layout->setSpacing(10);
    layout->addStretch(1);
    layout->addWidget(m_icon, 0, Qt::AlignHCenter);
    layout->addWidget(m_textCol, 0, Qt::AlignHCenter);
    layout->addStretch(1);
    setText(QStringLiteral("Pick a channel to start watching"), QStringLiteral("Choose one from the list — then use ↑ / ↓ to flip between channels."));
    hide();
}

QString IdleState::title() const
{
    return m_title->text();
}

QString IdleState::hint() const
{
    return m_hint->text();
}

void IdleState::setText(const QString &title, const QString &hint)
{
    m_title->setText(title);
    m_hint->setText(hint);
    m_hint->setVisible(!hint.isEmpty() && width() >= 260);
    fitText();
    m_icon->setPixmap(ambient::iconDisc(QStringLiteral("play"), 60, 28, devicePixelRatioF()));
}

void IdleState::resizeEvent(QResizeEvent *event)
{
    fitText();
    // Too small for the full treatment, PiP-sized or a squeezed video column: drop the hint first, then the headline, keeping the icon.
    m_textCol->setVisible(height() >= 200 && width() >= 170);
    m_hint->setVisible(!m_hint->text().isEmpty() && width() >= 260);
    m_icon->setVisible(height() >= 110);
    QWidget::resizeEvent(event);
}

void IdleState::fitText()
{
    // Word-wrapped labels inside an AlignHCenter'd item don't get height-for-width from the layout, so the column is sized for its width.
    const int w = qMax(120, qMin(400, width() - 48));
    m_textCol->setFixedWidth(w);
    // The hint wraps at the design's 340. The old fixed size goes first: a label's heightForWidth is capped by its maximum width.
    for (QLabel *label : {m_title, m_hint}) {
        const int lw = label == m_hint ? qMin(w, 340) : w;
        label->setMinimumSize(0, 0);
        label->setMaximumSize(QWIDGETSIZE_MAX, QWIDGETSIZE_MAX);
        label->setFixedSize(lw, label->heightForWidth(lw));
    }
}

void IdleState::paintEvent(QPaintEvent *)
{
    // The design's glow: colour A at 24% in an ellipse 60% by 70% of the box around (50%, 45%), gone by 70% of the way out. It reads as
    // "ready", not as a dead black rectangle.
    QPainter p(this);
    const QRectF box(width() * (0.5 - 0.6), height() * (0.45 - 0.7), width() * 1.2, height() * 1.4);
    QRadialGradient gradient(QPointF(0.5, 0.5), 0.5);
    gradient.setCoordinateMode(QGradient::ObjectBoundingMode);
    QColor glow = ambient::room().a();
    glow.setAlphaF(0.24f);
    gradient.setColorAt(0.0, glow);
    glow.setAlphaF(0.0f);
    gradient.setColorAt(0.7, glow);
    gradient.setColorAt(1.0, glow);
    p.fillRect(box, QBrush(gradient));
}

// ----------------------------------------------------------------------- ReconnectOverlay --- //
ReconnectOverlay::ReconnectOverlay(PlayerController *controller, QWidget *parent) : QWidget(parent), m_controller(controller)
{
    setObjectName(QStringLiteral("ReconnectPanel"));

    // The design's states: a busy ring (reconnecting) or a white disc with a mark (failed), a bold line, a dim one, the keys; no card: the
    // container dims the picture under them.
    m_spinner = new OverlaySpinner(30, this);
    m_icon = new QLabel(this);
    m_icon->setObjectName(QStringLiteral("ReconnectIcon"));
    m_icon->setFixedSize(52, 52);
    m_icon->setAlignment(Qt::AlignCenter);

    label = new QLabel(this);
    label->setObjectName(QStringLiteral("ReconnectText"));
    label->setFont(theme::font(16, 700));
    label->setAlignment(Qt::AlignCenter);
    label->setWordWrap(true);
    detail = new QLabel(this);
    detail->setObjectName(QStringLiteral("ReconnectDetail"));
    detail->setFont(theme::font(13.5));
    detail->setAlignment(Qt::AlignCenter);
    detail->setWordWrap(true);

    auto key = [this](const QString &text, const QString &kind) {
        auto *button = new ambient::FacePushButton(text, this);
        button->setFace(34);
        button->setLabelSize(13, 18);
        button->setIconKind(kind);
        button->setFocusPolicy(Qt::NoFocus);
        return button;
    };
    retry = key(QStringLiteral("Retry"), QStringLiteral("reload"));
    retry->setObjectName(QStringLiteral("ReconnectRetry"));
    connect(retry, &QPushButton::clicked, this, &ReconnectOverlay::onRetry);
    retryAlso = key(QStringLiteral("Retry"), QStringLiteral("reload"));
    retryAlso->setObjectName(QStringLiteral("ReconnectRetryAlso"));
    connect(retryAlso, &QPushButton::clicked, this, [this] {
        hideOverlay();
        m_controller->retry();
    });
    auto *keys = new QHBoxLayout;
    keys->setContentsMargins(0, 0, 0, 0);
    keys->setSpacing(0);  // the keys' rings make the design's gap
    keys->addStretch(1);
    keys->addWidget(retry);
    keys->addWidget(retryAlso);
    keys->addStretch(1);
    retry->hide();
    retryAlso->hide();

    auto *layout = new QVBoxLayout(this);
    layout->setContentsMargins(44, 30, 44, 30);
    layout->setSpacing(0);
    layout->addWidget(m_spinner, 0, Qt::AlignHCenter);
    layout->addWidget(m_icon, 0, Qt::AlignHCenter);
    m_titleGap = new QSpacerItem(0, 10, QSizePolicy::Minimum, QSizePolicy::Fixed);
    layout->addItem(m_titleGap);
    layout->addWidget(label);
    layout->addSpacing(8);
    layout->addWidget(detail);
    // The gap above the keys: collapsed when there are none, or the panel keeps an empty band at the bottom.
    m_btnGap = new QSpacerItem(0, 12 - ambient::FacePushButton::RING, QSizePolicy::Minimum, QSizePolicy::Fixed);
    layout->addItem(m_btnGap);
    layout->addLayout(keys);
    hide();
}

void ReconnectOverlay::showReconnecting(int attempt)
{
    const int total = m_controller->watchdog()->maxAttempts();
    set(Mode::Reconnecting, QStringLiteral("Reconnecting…"), total ? QStringLiteral("Attempt %1 of %2").arg(attempt).arg(total) : QStringLiteral("Attempt %1").arg(attempt), {});
}

void ReconnectOverlay::showFailed(const QString &title, const std::optional<QString> &detailText, const QString &action, std::function<void()> onAction, const QString &actionIcon)
{
    QString text = detailText.value_or(QString());
    if (!detailText) {
        text = m_controller->lastError();
        if (text.isEmpty())
            text = QStringLiteral("The channel isn't responding. It may be offline right now.");
    }
    m_onAction = std::move(onAction);
    m_actionIcon = actionIcon;
    set(Mode::Failed, title, text, action, QStringLiteral("unreachable"));
}

void ReconnectOverlay::set(Mode mode, const QString &title, const QString &detailText, const QString &action, const QString &icon)
{
    m_mode = mode;
    label->setText(title);
    detail->setText(detailText);
    detail->setVisible(!detailText.isEmpty());
    m_spinner->setVisible(mode == Mode::Reconnecting);
    m_icon->setVisible(!icon.isEmpty());
    if (!icon.isEmpty())
        m_icon->setPixmap(ambient::iconDisc(icon, 52, 24, devicePixelRatioF()));
    m_titleGap->changeSize(0, icon.isEmpty() ? 10 : 8, QSizePolicy::Minimum, QSizePolicy::Fixed);
    if (!action.isEmpty()) {
        auto *key = static_cast<ambient::FacePushButton *>(retry);
        key->setText(action);
        key->setIconKind(ambient::kindOf(m_actionIcon));
        key->setFixedSize(key->sizeHint());
        retryAlso->setFixedSize(retryAlso->sizeHint());
    }
    retry->setVisible(!action.isEmpty());
    // Beside a backup offer, Retry stays: the channel may come back.
    retryAlso->setVisible(!action.isEmpty() && m_onAction);
    m_btnGap->changeSize(0, action.isEmpty() ? 0 : 12 - ambient::FacePushButton::RING, QSizePolicy::Minimum, QSizePolicy::Fixed);
    invalidateLayouts(this);
    showPanel();
}

void ReconnectOverlay::hideOverlay()
{
    m_mode = Mode::Hidden;
    hide();
}

void ReconnectOverlay::onRetry()
{
    const std::function<void()> action = m_onAction;
    hideOverlay();
    if (action)
        action();
    else
        m_controller->retry();
}

void ReconnectOverlay::showPanel()
{
    fit();
    show();
    raise();
}

void ReconnectOverlay::fit()
{
    const QWidget *parent = parentWidget();
    const int w = parent ? qMax(200, qMin(500, parent->width() - 2 * kEdge)) : 500;
    setFixedWidth(w);
    detail->setMaximumWidth(340);
    QLayout *lay = layout();
    const int h = lay->hasHeightForWidth() ? lay->totalHeightForWidth(w) : lay->totalSizeHint().height();
    setFixedHeight(qMax(h, lay->totalMinimumSize().height()));
    centerInParent(this);
}

void ReconnectOverlay::reposition()
{
    // isHidden, not isVisible: a resize while the player page is off screen must still re-center a panel that will show on return.
    if (!isHidden())
        fit();
}

// ---------------------------------------------------------------------------------- Toast --- //
Toast::Toast(QWidget *parent) : QLabel(parent)
{
    setObjectName(QStringLiteral("Toast"));
    setWordWrap(true);
    setAlignment(Qt::AlignVCenter | Qt::AlignLeft);
    setWindowStyle(false);
    hide();
    m_timer.setSingleShot(true);
    connect(&m_timer, &QTimer::timeout, this, &QWidget::hide);
    m_spin.setInterval(16);
    connect(&m_spin, &QTimer::timeout, this, [this] {
        if (isHidden()) {
            m_spin.stop();
            return;
        }
        m_angle = (m_angle + 7) % 360;
        update(QRect(0, 0, contentsMargins().left(), height()));
    });
}

void Toast::setWindowStyle(bool on)
{
    m_window = on;
    setFont(theme::font(on ? 13 : 15));
    setMinimumHeight(on ? 40 : 46);
    applyMargins();
}

void Toast::applyMargins()
{
    // Room for the disc on the left: 8 in, 32 across (28 on a page), 10 to the text. A busy ring sits 10 in on a page, 18 across.
    const bool spin = m_icon == QLatin1String("spinner");
    if (m_window)
        setContentsMargins(spin ? 38 : 46, 9, 16, 9);
    else
        setContentsMargins(50, 12, 20, 12);
}

void Toast::flash(const QString &text, int msec, const QString &icon)
{
    if (parentWidget() && parentWidget()->width() < 300)
        return;  // PiP at its smallest: no room for a notice
    m_icon = icon;
    applyMargins();
    if (icon == QLatin1String("spinner"))
        m_spin.start();
    else
        m_spin.stop();
    setText(text);
    // A pill as long as its text, up to 560 px; a longer notice wraps.
    const int widest = qMin(560, qMax(220, parentWidget()->width() - 2 * kEdge));
    const QMargins m = contentsMargins();
    setFixedWidth(qMin(widest, fontMetrics().horizontalAdvance(text) + m.left() + m.right() + 2));
    adjustSize();
    show();
    raise();
    reposition();
    m_timer.start(msec);
}

void Toast::paintEvent(QPaintEvent *event)
{
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(Qt::NoPen);
        p.setBrush(m_window ? QColor(0x0E, 0x0F, 0x12) : QColor(0, 0, 0, kGlass));
        const double radius = std::min(m_window ? 22.0 : 23.0, height() / 2.0);
        p.drawRoundedRect(QRectF(rect()), radius, radius);
        if (m_icon == QLatin1String("spinner")) {
            const double ring = m_window ? 18 : 20;
            ambient::paintSpinner(&p, QRectF(m_window ? 10 : 14, (height() - ring) / 2.0, ring, ring), 2.5, m_angle);
        } else {
            const double d = m_window ? 28 : 32;
            const int glyph = m_window ? 14 : 16;
            const QRectF disc(8, (height() - d) / 2.0, d, d);
            p.setBrush(QColor(theme::FACE));
            p.drawEllipse(disc);
            if (!m_icon.isEmpty())
                p.drawPixmap(QPointF(disc.center().x() - glyph / 2.0, disc.center().y() - glyph / 2.0), ambient::icon(ambient::kindOf(m_icon), glyph, devicePixelRatioF()));
        }
    }
    QLabel::paintEvent(event);
}

void Toast::setBottomOffset(int px)
{
    m_bottom = px;
    if (!isHidden())
        reposition();
}

void Toast::reposition()
{
    if (parentWidget())
        move(qMax(0, (parentWidget()->width() - width()) / 2), qMax(0, parentWidget()->height() - height() - m_bottom));
}

// --------------------------------------------------------------------------- ResizeHandle --- //
ResizeHandle::ResizeHandle(VideoContainer *container, const QString &direction) : QWidget(container), m_container(container), m_dir(direction)
{
    static const std::map<QString, Qt::CursorShape> cursors = {
        {QStringLiteral("left"), Qt::SizeHorCursor},       {QStringLiteral("right"), Qt::SizeHorCursor},        {QStringLiteral("top"), Qt::SizeVerCursor},
        {QStringLiteral("bottom"), Qt::SizeVerCursor},     {QStringLiteral("topleft"), Qt::SizeFDiagCursor},    {QStringLiteral("bottomright"), Qt::SizeFDiagCursor},
        {QStringLiteral("topright"), Qt::SizeBDiagCursor}, {QStringLiteral("bottomleft"), Qt::SizeBDiagCursor},
    };
    setCursor(QCursor(cursors.at(direction)));
    setAttribute(Qt::WA_NoSystemBackground, true);
    if (direction == QLatin1String("bottomright"))  // the one visible grip brightens on hover
        setAttribute(Qt::WA_Hover, true);
    hide();
}

void ResizeHandle::paintEvent(QPaintEvent *)
{
    if (m_dir != QLatin1String("bottomright"))
        return;  // the rest are invisible, cursor only
    QPainter p(this);
    QColor c(theme::TEXT_HI);
    c.setAlpha(underMouse() || m_startRect ? 230 : 95);
    p.fillRect(width() - 10, height() - 4, 7, 2, c);
    p.fillRect(width() - 4, height() - 10, 2, 7, c);
}

bool ResizeHandle::event(QEvent *e)
{
    if (m_dir == QLatin1String("bottomright") && (e->type() == QEvent::HoverEnter || e->type() == QEvent::HoverLeave))
        update();
    return QWidget::event(e);
}

void ResizeHandle::mousePressEvent(QMouseEvent *event)
{
    if (event->button() == Qt::LeftButton) {
        m_startGlobal = event->globalPosition().toPoint();
        m_startRect = m_container->window()->geometry();
        event->accept();
    }
}

void ResizeHandle::mouseMoveEvent(QMouseEvent *event)
{
    if (!m_startRect)
        return;
    const QPoint g = event->globalPosition().toPoint();
    m_container->window()->setGeometry(compute(g.x() - m_startGlobal.x(), g.y() - m_startGlobal.y()));
    event->accept();
}

void ResizeHandle::mouseReleaseEvent(QMouseEvent *)
{
    m_startRect.reset();
    if (m_dir == QLatin1String("bottomright"))
        update();
}

QRect ResizeHandle::compute(int dx, int dy) const
{
    constexpr int kMinW = 240;
    const QRect r = *m_startRect;
    const int sr = r.x() + r.width();
    const int sb = r.y() + r.height();
    const double aspect = m_container->pipAspect();
    const int minH = qMax(1, static_cast<int>(kMinW / aspect));
    const bool leftSide = m_dir == QLatin1String("left") || m_dir == QLatin1String("topleft") || m_dir == QLatin1String("bottomleft");
    const bool topSide = m_dir == QLatin1String("top") || m_dir == QLatin1String("topleft") || m_dir == QLatin1String("topright");
    int w;
    int h;
    // Pure vertical edges drive the height; everything else drives the width.
    if (m_dir == QLatin1String("top") || m_dir == QLatin1String("bottom")) {
        h = qMax(minH, m_dir == QLatin1String("bottom") ? r.height() + dy : r.height() - dy);
        w = static_cast<int>(std::lrint(h * aspect));
    } else {
        w = qMax(kMinW, leftSide ? r.width() - dx : r.width() + dx);
        h = static_cast<int>(std::lrint(w / aspect));
    }
    // Anchor the edges that aren't being dragged.
    return QRect(leftSide ? sr - w : r.x(), topSide ? sb - h : r.y(), w, h);
}

// ---------------------------------------------------------------------------- VideoBadges --- //
VideoBadges::VideoBadges(QWidget *parent) : QWidget(parent)
{
    setObjectName(QStringLiteral("VideoBadges"));
    setAttribute(Qt::WA_TransparentForMouseEvents, true);
    // The design's glass pill: the tier in its colour, HDR, the frame rate, the clock.
    setFixedHeight(44);
    auto *row = new QHBoxLayout(this);
    row->setContentsMargins(18, 0, 18, 0);
    row->setSpacing(12);
    m_res = badge();
    m_hdr = badge(QStringLiteral("HDR"));
    m_fps = badge();
    m_fps->setObjectName(QStringLiteral("VideoFps"));
    m_fps->setFont(theme::font(13.5, 500, 100, true));
    for (QLabel *b : {m_res, m_hdr, m_fps})
        row->addWidget(b, 0, Qt::AlignVCenter);
    m_clock = new QLabel(this);
    m_clock->setObjectName(QStringLiteral("VideoClock"));
    m_clock->setFont(theme::font(16, 700, 100, true));
    row->addWidget(m_clock, 0, Qt::AlignVCenter);
    m_tick.setInterval(10000);
    connect(&m_tick, &QTimer::timeout, this, &VideoBadges::updateClock);
    updateClock();
    setVideo(std::nullopt, std::nullopt, false);
}

QLabel *VideoBadges::badge(const QString &text)
{
    auto *b = new QLabel(text, this);
    b->setObjectName(QStringLiteral("VideoBadge"));
    b->setFont(theme::font(13.5, 700));
    b->setAlignment(Qt::AlignCenter);
    return b;
}

void VideoBadges::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(0, 0, 0, kGlass));
    p.drawRoundedRect(QRectF(rect()), height() / 2.0, height() / 2.0);
}

void VideoBadges::updateClock()
{
    m_clock->setText(appclock::nowLocal().toString(QStringLiteral("HH:mm")));  // the bench's frozen clock in a photograph
}

void VideoBadges::showEvent(QShowEvent *event)
{
    updateClock();
    m_tick.start();
    QWidget::showEvent(event);
}

void VideoBadges::hideEvent(QHideEvent *event)
{
    m_tick.stop();
    QWidget::hideEvent(event);
}

void VideoBadges::setVideo(const std::optional<std::pair<qint64, qint64>> &size, std::optional<double> fps, bool hdr)
{
    QString tier;
    QString tone;
    if (size) {
        const qint64 w = size->first;
        const qint64 h = size->second;
        if (h >= 2000 || w >= 3500) {
            tier = QStringLiteral("4K");
            tone = QStringLiteral("uhd");
        } else if (h >= 1000 || w >= 1900) {
            tier = QStringLiteral("FHD");
            tone = QStringLiteral("hd");
        } else if (h >= 700 || w >= 1200) {
            tier = QStringLiteral("HD");
            tone = QStringLiteral("hd");
        } else {
            tier = QStringLiteral("SD");
        }
    }
    const QString fpsText = fps && *fps != 0.0 ? QStringLiteral("%1 fps").arg(std::lrint(*fps)) : QString();
    const bool showHdr = hdr && size;
    const QString key = tier + QLatin1Char('|') + tone + QLatin1Char('|') + fpsText + QLatin1Char('|') + QString::number(showHdr);
    if (m_hasKey && key == m_key)
        return;
    m_hasKey = true;
    m_key = key;
    m_res->setVisible(!tier.isEmpty());
    if (!tier.isEmpty()) {
        m_res->setText(tier);
        m_res->setProperty("tone", tone);
        repolish(m_res);
    }
    m_hdr->setVisible(showHdr);
    m_fps->setText(fpsText);
    m_fps->setVisible(!fpsText.isEmpty());
    layout()->invalidate();
    adjustSize();
}

// ------------------------------------------------------------------------- NowPlayingCard --- //
namespace {
// The programme's progress on the card: a 3 px line, the room's gradient on a faint track.
class CardProgress : public QWidget {
public:
    explicit CardProgress(QWidget *parent) : QWidget(parent)
    {
        setFixedSize(140, 3);
        connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
    }
    void setFraction(double fraction)
    {
        fraction = qBound(0.0, fraction, 1.0);
        if (fraction != m_fraction) {
            m_fraction = fraction;
            update();
        }
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(Qt::NoPen);
        const QRectF r(rect());
        p.setBrush(QColor(255, 255, 255, 56));
        p.drawRoundedRect(r, 1.5, 1.5);
        if (m_fraction > 0) {
            p.setBrush(ambient::room().gradient(r));
            p.drawRoundedRect(QRectF(0, 0, r.width() * m_fraction, r.height()), 1.5, 1.5);
        }
    }

private:
    double m_fraction = 0.0;
};
}  // namespace

NowPlayingCard::NowPlayingCard(QWidget *parent, FrameSync *frameSync) : QWidget(parent)
{
    // The design's card: black glass, the channel's logo disc, its name with Live, the programme and its times around a progress line.
    setObjectName(QStringLiteral("NowPlayingCard"));

    m_logo = new QLabel(this);
    m_logo->setObjectName(QStringLiteral("NowPlayingLogo"));
    m_logo->setFixedSize(48, 48);
    m_logo->setAlignment(Qt::AlignCenter);

    // Long names and programmes elide to the card's width instead of being hard-clipped mid-word.
    m_name = new ElidedLabel(QString(), this);
    m_name->setObjectName(QStringLiteral("NowPlayingName"));
    m_name->setFont(theme::font(18, 700));
    m_live = new QFrame(this);
    m_live->setObjectName(QStringLiteral("NowPlayingLive"));
    m_live->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
    auto *liveRow = new QHBoxLayout(m_live);
    liveRow->setContentsMargins(0, 0, 0, 0);
    liveRow->setSpacing(7);
    // The pulse repaints just after a video frame: see FrameSync.
    theme::LiveDot::Schedule schedule;
    if (frameSync)
        schedule = [frameSync](std::function<void()> fn) { frameSync->callSoon(std::move(fn)); };
    auto *dot = new theme::LiveDot(theme::LIVE, 7, nullptr, schedule);
    liveRow->addWidget(dot, 0, Qt::AlignVCenter);
    auto *liveText = new QLabel(QStringLiteral("Live"));
    liveText->setObjectName(QStringLiteral("NowPlayingLiveText"));
    liveText->setFont(theme::font(14, 700));
    liveRow->addWidget(liveText);
    auto *nameRow = new QHBoxLayout;
    nameRow->setSpacing(12);
    nameRow->addWidget(m_name);
    nameRow->addWidget(m_live, 0, Qt::AlignVCenter);
    nameRow->addStretch(1);

    m_program = new ElidedLabel(QString(), this);
    m_program->setObjectName(QStringLiteral("NowPlayingProgram"));
    m_program->setFont(theme::font(14.5));

    m_start = new QLabel(this);
    m_start->setObjectName(QStringLiteral("NowPlayingTime"));
    m_start->setFont(theme::font(12.5, 400, 100, true));
    m_end = new QLabel(this);
    m_end->setObjectName(QStringLiteral("NowPlayingTime"));
    m_end->setFont(theme::font(12.5, 400, 100, true));
    m_progress = new CardProgress(this);
    auto *timeRow = new QHBoxLayout;
    timeRow->setContentsMargins(0, 0, 0, 0);
    timeRow->setSpacing(10);
    timeRow->addWidget(m_start);
    timeRow->addWidget(m_progress, 0, Qt::AlignVCenter);
    timeRow->addWidget(m_end);
    timeRow->addStretch(1);
    m_timeBox = new QWidget(this);
    m_timeBox->setLayout(timeRow);

    auto *col = new QVBoxLayout;
    col->setSpacing(5);
    col->addLayout(nameRow);
    col->addWidget(m_program);
    col->addWidget(m_timeBox);

    auto *root = new QHBoxLayout(this);
    root->setContentsMargins(14, 14, 20, 14);
    root->setSpacing(16);
    // The logo centers against the whole column of name, programme and time, not just its top line.
    root->addWidget(m_logo, 0, Qt::AlignVCenter);
    root->addLayout(col, 1);
    setMaximumWidth(MAX_WIDTH);
    hide();
}

void NowPlayingCard::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(0, 0, 0, kGlass));
    p.drawRoundedRect(QRectF(rect()), 22, 22);
}

void NowPlayingCard::setCardMaxWidth(int width)
{
    width = qMax(MIN_WIDTH, qMin(MAX_WIDTH, width));
    if (width != maximumWidth()) {
        setMaximumWidth(width);
        fitContent();
    }
}

void NowPlayingCard::setChannel(const QString &name, const QPixmap &logo, std::optional<qint64> number)
{
    Q_UNUSED(number);
    m_hasChannel = !name.isEmpty();
    m_rawName = textfmt::cleanName(name);
    m_name->setText(m_rawName);
    // The logo on its disc, or the name's initials on a disc tinted by it until a logo lands.
    m_logo->setPixmap(ambient::logoDisc(logo, m_rawName, 48, devicePixelRatioF()));
    clearProgram();
    fitContent();
}

void NowPlayingCard::clear()
{
    m_hasChannel = false;
    m_name->setText({});
    clearProgram();
    hide();
}

void NowPlayingCard::setLogo(const QPixmap &logo)
{
    if (!logo.isNull())
        m_logo->setPixmap(ambient::logoDisc(logo, m_rawName, 48, devicePixelRatioF()));
}

void NowPlayingCard::setProgram(const QString &program, const QString &start, const QString &end, double fraction)
{
    if (!program.isEmpty()) {
        m_program->setText(textfmt::cleanName(program));
        m_program->show();
        m_start->setText(start);
        m_end->setText(end);
        static_cast<CardProgress *>(m_progress)->setFraction(fraction);
        m_timeBox->show();
    } else {
        clearProgram();
    }
    fitContent();
}

void NowPlayingCard::clearProgram()
{
    m_program->hide();
    m_timeBox->hide();
}

void NowPlayingCard::fitContent()
{
    // The design's card is as wide as it may be, 460 where there's room, whatever the name's length.
    invalidateLayouts(this);
    resize(maximumWidth(), sizeHint().height());
}

// ------------------------------------------------------------------------- VideoContainer --- //
VideoContainer::VideoContainer(MpvGlWidget *videoWidget, PlayerController *controller, QWidget *parent) : QWidget(parent), video(videoWidget), m_controller(controller)
{
    // The letterbox black comes from the theme's QWidget#VideoSurface. It must not be a selector-less local stylesheet: that cascades into
    // every overlay child and turns the glass panels into opaque black slabs.
    setObjectName(QStringLiteral("VideoSurface"));
    setAttribute(Qt::WA_StyledBackground, true);
    setMouseTracking(true);

    video->setParent(this);
    video->setMouseTracking(true);
    video->installEventFilter(this);

    idleState = new IdleState(this);
    m_dim = new QWidget(this);
    m_dim->setObjectName(QStringLiteral("VideoDim"));
    m_dim->setAttribute(Qt::WA_StyledBackground, true);
    m_dim->setAttribute(Qt::WA_TransparentForMouseEvents, true);
    m_dim->hide();
    osd = new OsdBar(controller, this);
    channelLabel = new ChannelLabel(this);
    statusPanel = new StatusPanel(this);
    reconnect = new ReconnectOverlay(controller, this);
    statusPanel->installEventFilter(this);  // their showing and hiding shows and hides the dim
    reconnect->installEventFilter(this);
    toast = new Toast(this);
    // Overlay repaints that can wait a frame run just after one.
    m_frameSync = new FrameSync(this, video);
    nowPlaying = new NowPlayingCard(this, m_frameSync);
    // A small top-right utility button: reload the channel, toggle HLS. The main window attaches the menu; this only owns its placement.
    auto *gear = new ambient::FacePushButton(QString(), this);
    gear->setObjectName(QStringLiteral("VideoGearBtn"));
    gear->setProperty("variant", QStringLiteral("face"));
    gear->setIconKind(QStringLiteral("player_menu"));
    gear->setFace(48);
    gear->setFixedSize(gear->sizeHint());
    gearBtn = gear;
    gearBtn->setFocusPolicy(Qt::NoFocus);
    gearBtn->setToolTip(QStringLiteral("Player menu"));
    // Quality badges and the clock ride along left of the gear, with the same show and hide lifecycle.
    badges = new VideoBadges(this);
    badges->hide();
    gearBtn->installEventFilter(this);
    nowPlaying->installEventFilter(this);  // its width decides the badges' room
    // Eight border resize grips, shown only in PiP.
    for (const char *direction : {"top", "bottom", "left", "right", "topleft", "topright", "bottomleft", "bottomright"})
        m_resizeHandles.append(new ResizeHandle(this, QString::fromLatin1(direction)));

    connect(osd, &OsdBar::fullscreenRequested, this, &VideoContainer::fullscreenRequested);
    connect(osd, &OsdBar::pipRequested, this, &VideoContainer::pipRequested);
    connect(osd, &OsdBar::skipBackRequested, this, &VideoContainer::skipBackRequested);
    connect(osd, &OsdBar::skipForwardRequested, this, &VideoContainer::skipForwardRequested);

    // Auto-hide the OSD after inactivity.
    m_hideTimer.setSingleShot(true);
    connect(&m_hideTimer, &QTimer::timeout, this, &VideoContainer::maybeHideOsd);

    // Keepalive repaints during a native window drag, so the video keeps playing while Windows runs its modal move loop.
    m_dragKeepalive.setInterval(15);
    connect(&m_dragKeepalive, &QTimer::timeout, video, qOverload<>(&QWidget::update));

    // Live stats run only while something's loaded, this view is on screen and the OSD, which shows every readout they feed, is up. Each
    // tick's label and bar repaints run just after the next video frame.
    m_statsTimer.setInterval(kStatsIntervalMs);
    connect(&m_statsTimer, &QTimer::timeout, this, [this] { m_frameSync->callSoon([this] { updateLiveStats(); }); });

    connect(controller, &PlayerController::channelChanged, this, &VideoContainer::onChannelChanged);
    // A safety net: any user-initiated load or reload clears a showing overlay.
    connect(controller, &PlayerController::channelChanged, reconnect, &ReconnectOverlay::hideOverlay);
    connect(controller, &PlayerController::hwdecWarning, toast, [this](const QString &text) { toast->flash(text, 6000, QStringLiteral("warning")); });
    connect(controller->watchdog(), &ReconnectWatchdog::reconnecting, this, &VideoContainer::onReconnecting);
    connect(controller->watchdog(), &ReconnectWatchdog::recovered, this, &VideoContainer::onRecovered);
    connect(controller->watchdog(), &ReconnectWatchdog::failed, this, &VideoContainer::onWatchdogFailed);
    connect(controller, &PlayerController::playbackStarted, this, &VideoContainer::onPlaybackStarted);
    connect(controller, &PlayerController::stopped, this, &VideoContainer::onStopped);

    // Nothing's loaded yet: start on the empty state.
    setIdle(!controller->currentStream().has_value());
    if (!m_idle)
        showOsd();
}

void VideoContainer::refreshTheme()
{
    osd->setStyleSheet(theme::OSD_STYLE);
    {
        const QSignalBlocker block(osd->btnLowLat);
        osd->refreshLowLat(m_controller->lowLatency());
    }
    idleState->setText(idleState->title(), idleState->hint());
    update();
}

int VideoContainer::edge() const
{
    if (m_pip)
        return 0;
    if (m_fullscreen && width() >= 900)
        return kEdgeFull;
    return width() >= 560 ? kEdge : kEdgeTight;
}

void VideoContainer::placeOsd()
{
    const bool pill = m_pip || crowded();
    osd->setCompact(pill);
    osd->setTiny(pill && width() < 300);
    const QSize hint = osd->sizeHint();
    const int barH = hint.height();
    if (pill) {
        // A pill of four keys, centred near the foot of the little window: 12 up, 6 at the smallest.
        const int w = qMin(width(), hint.width());
        osd->setGeometry((width() - w) / 2, height() - barH - (width() < 300 ? 6 : 12), w, barH);
    } else {
        // The design's bar: up to 1280 px, centred, inset from the edges.
        const int m = edge();
        const int w = qMax(0, qMin(1280, width() - 2 * m));
        osd->setGeometry((width() - w) / 2, height() - barH - m, w, barH);
    }
    toast->setBottomOffset(height() - osd->y() + 20);  // keep transient toasts clear of the bar
}

void VideoContainer::placeGear()
{
    // The key's face sits at the inset; its widget keeps RING px around the face for the hover halo.
    const int m = crowded() ? 2 : edge();  // clear of the small keys under it
    gearBtn->move(width() - gearBtn->width() - m + ambient::FacePushButton::RING, m - ambient::FacePushButton::RING);
}

int VideoContainer::cardRoom() const
{
    return width() - 2 * edge() - (gearBtn->width() - 2 * ambient::FacePushButton::RING) - 12;
}

bool VideoContainer::cardFits() const
{
    return !m_pip && cardRoom() >= NowPlayingCard::MIN_WIDTH;
}

void VideoContainer::setStandInForTests(const QColor &a, const QColor &b)
{
    m_standIn = std::pair(a, b);
    video->hide();
    update();
}

void VideoContainer::paintEvent(QPaintEvent *event)
{
    QWidget::paintEvent(event);
    if (m_standIn) {
        QPainter p(this);
        if (m_standIn->first.isValid())
            ambient::paintPicture(&p, QRectF(rect()), m_standIn->first, m_standIn->second, 0);
        else
            p.fillRect(rect(), Qt::black);
    }
}

void VideoContainer::resizeEvent(QResizeEvent *event)
{
    video->setGeometry(rect());
    m_dim->setGeometry(rect());
    idleState->setGeometry(rect());
    placeOsd();
    const int m = edge();
    nowPlaying->setCardMaxWidth(cardRoom());
    nowPlaying->move(m, m);
    placeGear();
    if (!cardFits())
        nowPlaying->hide();
    else if (nowPlaying->isHidden() && nowPlaying->hasChannel())
        revealOverlays();  // grew back past the threshold: the window re-showing at full size after PiP passes through a tiny one, say
    restack();
    layoutResizeHandles();
    channelLabel->setInset(m_pip ? 12 : edge());
    channelLabel->reposition();
    if (m_pip && width() < 300) {
        // At PiP's smallest only the keys fit.
        channelLabel->hide();
        toast->hide();
    }
    reconnect->reposition();
    if (!statusPanel->isHidden())
        statusPanel->fit();
    toast->reposition();
    QWidget::resizeEvent(event);
}

void VideoContainer::restack()
{
    // Bottom to top: video, idle state, OSD, card and gear, banner, status, reconnect panel, toast, and the resize grips in PiP.
    idleState->raise();
    m_dim->raise();
    osd->raise();
    nowPlaying->raise();
    gearBtn->raise();
    badges->raise();
    channelLabel->raise();
    statusPanel->raise();
    reconnect->raise();
    toast->raise();
    if (m_pip)
        for (ResizeHandle *handle : std::as_const(m_resizeHandles))
            handle->raise();
}

void VideoContainer::layoutResizeHandles()
{
    constexpr int t = 6;   // edge thickness
    constexpr int c = 14;  // corner size
    const int w = width();
    const int h = height();
    const int midW = qMax(0, w - 2 * c);
    const int midH = qMax(0, h - 2 * c);
    const std::map<QString, QRect> geometries = {
        {QStringLiteral("top"), QRect(c, 0, midW, t)},         {QStringLiteral("bottom"), QRect(c, h - t, midW, t)},
        {QStringLiteral("left"), QRect(0, c, t, midH)},        {QStringLiteral("right"), QRect(w - t, c, t, midH)},
        {QStringLiteral("topleft"), QRect(0, 0, c, c)},        {QStringLiteral("topright"), QRect(w - c, 0, c, c)},
        {QStringLiteral("bottomleft"), QRect(0, h - c, c, c)}, {QStringLiteral("bottomright"), QRect(w - c, h - c, c, c)},
    };
    for (ResizeHandle *handle : std::as_const(m_resizeHandles)) {
        handle->setGeometry(geometries.at(handle->direction()));
        if (m_pip)
            handle->raise();
    }
}

void VideoContainer::showEvent(QShowEvent *event)
{
    QWidget::showEvent(event);
    syncStatsTimer();
}

void VideoContainer::hideEvent(QHideEvent *event)
{
    QWidget::hideEvent(event);
    syncStatsTimer();
}

void VideoContainer::syncStatsTimer()
{
    const bool want = isVisible() && m_controller->currentStream().has_value() && !osd->isHidden();
    if (want && !m_statsTimer.isActive()) {
        m_statsTimer.start();
        updateLiveStats();  // don't wait a whole tick to fill in
    } else if (!want && m_statsTimer.isActive()) {
        m_statsTimer.stop();
    }
}

// Places the quality badges left of the gear and shows them exactly when the gear shows, unless they'd collide with the now-playing card
// or there's nothing to say yet. Also tells the OSD which readouts the card and badges already carry, judged for the OSD-up state so the
// answer doesn't flip as the overlays auto-hide.
void VideoContainer::syncBadges()
{
    badges->adjustSize();
    const int x = gearBtn->x() + ambient::FacePushButton::RING - badges->width() - 10;
    badges->move(x, gearBtn->y() + (gearBtn->height() - badges->height()) / 2);
    const bool besideCard = x > nowPlaying->geometry().right() + 16;
    const bool hasContent = badges->hasKey() && (badges->resBadge()->isVisibleTo(badges) || badges->fpsBadge()->isVisibleTo(badges));
    const bool want = !crowded() && gearBtn->isVisible() && (nowPlaying->isHidden() || besideCard) && hasContent;
    if (want != badges->isVisible())
        badges->setVisible(want);
    if (want)
        badges->raise();
    const bool cardUp = nowPlaying->hasChannel() && cardFits();
    const bool resBadge = !m_pip && hasContent && badges->resBadge()->isVisibleTo(badges) && (besideCard || !cardUp);
    osd->setShownElsewhere(cardUp, resBadge);
}

void VideoContainer::syncDim()
{
    m_dim->setVisible(!statusPanel->isHidden() || !reconnect->isHidden());
}

bool VideoContainer::eventFilter(QObject *watched, QEvent *event)
{
    if (watched == statusPanel || watched == reconnect) {
        if (event->type() == QEvent::Show || event->type() == QEvent::Hide)
            syncDim();
        return false;
    }
    if (watched == gearBtn || watched == nowPlaying) {
        const QEvent::Type t = event->type();
        if (t == QEvent::Show || t == QEvent::Hide || t == QEvent::Move || t == QEvent::Resize)
            syncBadges();
        return false;
    }
    if (watched == video) {
        const QEvent::Type t = event->type();
        auto *mouse = static_cast<QMouseEvent *>(event);
        if (t == QEvent::MouseButtonPress && m_pip && mouse->button() == Qt::LeftButton) {
            showOsd();
            if (startNativeMove())
                return true;
            m_dragOffset = mouse->globalPosition().toPoint() - window()->frameGeometry().topLeft();  // a manual move through mouse moves
            return true;
        }
        if (t == QEvent::MouseMove) {
            if (m_pip && m_dragOffset && (mouse->buttons() & Qt::LeftButton)) {
                window()->move(mouse->globalPosition().toPoint() - *m_dragOffset);
                showOsd();
                return true;
            }
            showOsd();
        } else if (t == QEvent::MouseButtonRelease) {
            m_dragOffset.reset();
        } else if (t == QEvent::MouseButtonDblClick && !m_pip) {
            if (!m_idle)
                emit fullscreenRequested();
            return true;
        }
    }
    return QWidget::eventFilter(watched, event);
}

void VideoContainer::mouseMoveEvent(QMouseEvent *event)
{
    showOsd();
    QWidget::mouseMoveEvent(event);
}

void VideoContainer::mouseDoubleClickEvent(QMouseEvent *event)
{
    if (!m_pip && !m_idle)
        emit fullscreenRequested();
    QWidget::mouseDoubleClickEvent(event);
}

void VideoContainer::setFullscreen(bool on)
{
    m_fullscreen = on;
    osd->setFullscreenShown(on);
    // The design's fullscreen insets are wider: re-place everything for them.
    placeOsd();
    nowPlaying->move(edge(), edge());
    placeGear();
    showOsd();
}

void VideoContainer::showStatus(const QString &text, bool busy)
{
    m_statusText = text;
    statusPanel->setStatus(text, busy);
    // A failure or reconnect panel says more than a generic status would.
    if (reconnect->mode() != ReconnectOverlay::Mode::Hidden) {
        statusPanel->hide();
    } else {
        statusPanel->show();
        statusPanel->raise();
    }
    syncIdleVisibility();
}

void VideoContainer::clearStatus()
{
    m_statusText.reset();
    statusPanel->hide();
    syncIdleVisibility();
}

void VideoContainer::setIdle(bool idle, const std::optional<QString> &title, const std::optional<QString> &hint)
{
    if (title || hint)
        idleState->setText(title.value_or(idleState->title()), hint.value_or(idleState->hint()));
    m_idle = idle;
    if (m_idle) {
        m_hideTimer.stop();
        osd->hide();
        nowPlaying->hide();
        gearBtn->hide();
        unsetCursor();
        syncStatsTimer();
    }
    syncIdleVisibility();
}

void VideoContainer::syncIdleVisibility()
{
    // A status panel replaces the idle copy rather than stacking a second centered block on top of it.
    const bool show = m_idle && !m_statusText;
    idleState->setVisible(show);
    if (show)
        idleState->setGeometry(rect());
}

void VideoContainer::setPip(bool on)
{
    m_pip = on;
    osd->setCompact(on);
    placeOsd();  // compact mode changes the bar's height
    if (on) {
        nowPlaying->hide();  // too small for the now-playing card
        gearBtn->hide();
    }
    for (ResizeHandle *handle : std::as_const(m_resizeHandles)) {
        handle->setVisible(on);
        if (on)
            handle->raise();
    }
    m_dragOffset.reset();
    // resizeEvent re-places the card and gear for the new edge inset, but the window may not change size on the way out.
    const int m = edge();
    nowPlaying->move(m, m);
    placeGear();
    showOsd();
    // showOsd only restacks on a hidden-to-shown transition, and the OSD is usually already up, so bring the card and gear back explicitly.
    revealOverlays();
}

void VideoContainer::setSharing(bool on)
{
    m_sharing = on;
    osd->setSharing(on);
    placeOsd();
    syncBadges();
}

double VideoContainer::pipAspect() const
{
    const std::optional<std::pair<qint64, qint64>> size = m_controller->videoSize();
    if (size && size->second != 0)
        return static_cast<double>(size->first) / static_cast<double>(size->second);
    return 16.0 / 9.0;
}

// Drags the window through the OS's move loop, smooth at the full refresh rate. Windows moves the window in its own loop, decoupled from
// the vsync-paced paint loop. That modal loop still dispatches timer messages, so a keepalive repaint timer keeps mpv frames flowing.
bool VideoContainer::startNativeMove()
{
    m_dragKeepalive.start();
    ReleaseCapture();
    // WM_NCLBUTTONDOWN with HTCAPTION: "drag this window". It blocks until the mouse is released.
    SendMessageW(reinterpret_cast<HWND>(window()->winId()), WM_NCLBUTTONDOWN, HTCAPTION, 0);
    m_dragKeepalive.stop();
    return true;
}

void VideoContainer::setControlsBelow(bool on)
{
    if (on == m_controlsBelow)
        return;
    m_controlsBelow = on;
    if (on) {
        m_hideTimer.stop();
        osd->hide();
        nowPlaying->hide();
        gearBtn->hide();
        badges->hide();
        unsetCursor();
        syncStatsTimer();
    }
}

void VideoContainer::showOsd()
{
    if (m_idle || m_controlsBelow)
        return;  // nothing to control while nothing's loaded, and the split view's controls are under the video
    // Only restack and repaint on a hidden-to-shown transition: doing the raises on every mouse move made PiP window dragging stutter.
    if (osd->isHidden()) {
        osd->show();
        osd->raise();
        if (m_pip) {
            for (ResizeHandle *handle : std::as_const(m_resizeHandles))
                handle->raise();
        } else {
            revealOverlays();
        }
        unsetCursor();
        syncStatsTimer();  // fresh readouts the moment it shows
    }
    m_hideTimer.start(kOsdHideMs);
}

// Shows the now-playing card and gear alongside a visible OSD: the one place that decides it, so channel changes, OSD reveal and leaving
// PiP can't drift apart.
void VideoContainer::revealOverlays()
{
    if (m_idle || m_controlsBelow || osd->isHidden())
        return;
    if (m_pip) {
        // The design's PiP: the channel chip comes with the keys, where the card can't fit.
        if (channelLabel->hasChannel() && width() >= 300) {
            channelLabel->setInset(12);
            channelLabel->fit();
            channelLabel->reposition();
            channelLabel->show();
            channelLabel->raise();
        }
        return;
    }
    if (nowPlaying->hasChannel() && cardFits()) {
        const int m = edge();
        nowPlaying->move(m, m);
        nowPlaying->show();
        nowPlaying->raise();
    }
    gearBtn->show();
    gearBtn->raise();
}

void VideoContainer::maybeHideOsd()
{
    if (m_controller->paused()) {
        m_hideTimer.start(kOsdHideMs);
        return;
    }
    if (osd->underMouse() || gearBtn->underMouse() || (gearBtn->menu() && gearBtn->menu()->isVisible())) {
        m_hideTimer.start(kOsdHideMs);
        return;
    }
    osd->hide();
    nowPlaying->hide();
    gearBtn->hide();
    if (m_pip)
        channelLabel->hide();
    syncStatsTimer();  // nothing on screen to refresh
    if (m_fullscreen)
        setCursor(QCursor(Qt::BlankCursor));
}

void VideoContainer::onChannelChanged(const Stream &stream)
{
    const QString display = stream.name.isEmpty() ? QString() : textfmt::cleanName(stream.name);
    // First, so showStatus below doesn't defer to a stale failure panel.
    reconnect->hideOverlay();
    setIdle(false);
    osd->setBuffer(0.0);
    osd->setChannelName(display);
    osd->syncFromController();
    syncStatsTimer();
    if (!stream.name.isEmpty()) {
        // The logo and programme come from the main window.
        nowPlaying->setChannel(stream.name, {}, stream.num);
        channelLabel->setChannel(display, stream.num);
        if (!cardFits() && !m_pip)
            channelLabel->flash(display);  // the card names the channel: the banner only flashes where the card can't show
        showOsd();
        revealOverlays();
    }
    syncBadges();  // the OSD's name and resolution tiers follow the new card
    if (!m_controller->hasStarted())
        showStatus(display.isEmpty() ? QStringLiteral("Connecting…") : QStringLiteral("Tuning in to %1…").arg(display));
}

void VideoContainer::onPlaybackStarted()
{
    clearStatus();
    // A late start, a reload that connected after the watchdog gave up, supersedes the failure panel.
    if (reconnect->mode() == ReconnectOverlay::Mode::Failed)
        reconnect->hideOverlay();
}

void VideoContainer::onReconnecting(int attempt)
{
    clearStatus();
    reconnect->showReconnecting(attempt);
}

void VideoContainer::onRecovered()
{
    if (reconnect->mode() != ReconnectOverlay::Mode::Hidden)
        reconnect->hideOverlay();
}

void VideoContainer::onWatchdogFailed()
{
    clearStatus();
    reconnect->showFailed();
}

void VideoContainer::onStopped()
{
    // Nothing's loaded any more: blank every readout, go idle.
    clearStatus();
    reconnect->hideOverlay();
    channelLabel->hide();
    nowPlaying->clear();
    osd->setChannelName({});
    osd->setBuffer(0.0);
    syncStatsTimer();
    setIdle(true);
}

void VideoContainer::updateLiveStats()
{
    if (!m_controller->currentStream()) {
        syncStatsTimer();
        return;
    }
    const auto [fps, hdr] = m_controller->videoFormat();
    badges->setVideo(m_controller->videoSize(), fps, hdr);
    syncBadges();
    osd->updateLiveStats(m_controller->videoSize(), m_controller->secondsBehindLive());
    // Buffer health against the active readahead target. The raw cache span, not secondsBehindLive, which includes live drift.
    const std::optional<double> buffered = m_controller->bufferedSeconds();
    const double target = m_controller->lowLatency() ? 3.0 : 20.0;
    osd->setBuffer(buffered && *buffered != 0.0 ? *buffered / target : 0.0);
}
