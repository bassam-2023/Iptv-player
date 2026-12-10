#include "ui/widgets.h"

#include "ui/ambient.h"
#include <QAbstractScrollArea>

#include "ui/icons.h"
#include "ui/motion.h"
#include "ui/theme.h"

#include <QAbstractSlider>
#include <QEvent>
#include <QHBoxLayout>
#include <QLabel>
#include <QLinearGradient>
#include <QPainter>
#include <QPaintEvent>
#include <QPushButton>
#include <QScrollArea>
#include <QStyle>
#include <QTimer>
#include <QVBoxLayout>

// ------------------------------------------------------------------------- fast scrolling --- //

SolidContent::SolidContent(const QString &background, QWidget *parent) : QWidget(parent), m_background(background)
{
    setAttribute(Qt::WA_OpaquePaintEvent, true);
    if (&m_background == &theme::APP_BG)
        connect(&ambient::room(), &ambient::Room::glowChanged, this, qOverload<>(&QWidget::update));
}

void SolidContent::paintEvent(QPaintEvent *event)
{
    QPainter p(this);
    if (&m_background != &theme::APP_BG) {
        p.fillRect(event->rect(), theme::qcolor(m_background));
        return;
    }
    // The room, fixed to this content: inside a scroll area, the glow scrolls with the page, so Qt can keep moving pixels.
    const auto *viewport = parentWidget();
    const auto *area = viewport ? qobject_cast<const QAbstractScrollArea *>(viewport->parentWidget()) : nullptr;
    const QPoint shift = area && area->viewport() == viewport ? -pos() : QPoint();
    ambient::paintRoom(&p, this, event->rect(), shift);
}

namespace {
constexpr int kTrackMargin = 8;  // the QSS margin: 4 px at either end
constexpr int kHandleMin = 32;   // the QSS min-height
}  // namespace

SolidScrollBar::SolidScrollBar(const QString &background, QWidget *parent) : QScrollBar(Qt::Vertical, parent), m_background(background)
{
    if (&m_background == &theme::APP_BG || &m_background == &theme::SURFACE_DEEP)
        connect(&ambient::room(), &ambient::Room::glowChanged, this, qOverload<>(&QWidget::update));
}

void SolidScrollBar::showEvent(QShowEvent *event)
{
    QScrollBar::showEvent(event);
    setAttribute(Qt::WA_OpaquePaintEvent, true);  // polishing with the stylesheet clears it
}

void SolidScrollBar::changeEvent(QEvent *event)
{
    QScrollBar::changeEvent(event);
    if (event->type() == QEvent::StyleChange)
        setAttribute(Qt::WA_OpaquePaintEvent, true);
}

// Where the style puts the handle, by its own integer arithmetic.
int SolidScrollBar::handlePosition() const
{
    const int low = minimum();
    const int high = maximum();
    const int track = height() - kTrackMargin;
    const int handle = qMax(kHandleMin, pageStep() * track / qMax(1, high - low + pageStep()));
    return QStyle::sliderPositionFromValue(low, high, value(), track - handle);
}

void SolidScrollBar::sliderChange(SliderChange change)
{
    const int y = handlePosition();
    if (change == SliderValueChange && y == m_handleY)
        return;
    m_handleY = y;
    QScrollBar::sliderChange(change);
}

void SolidScrollBar::resizeEvent(QResizeEvent *event)
{
    QScrollBar::resizeEvent(event);
    m_handleY = handlePosition();
}

void SolidScrollBar::paintEvent(QPaintEvent *event)
{
    {
        QPainter p(this);
        if (&m_background == &theme::APP_BG || &m_background == &theme::SURFACE_DEEP)
            ambient::paintRoom(&p, this, event->rect());
        else
            p.fillRect(event->rect(), theme::qcolor(m_background));
    }
    QScrollBar::paintEvent(event);
}

// ----------------------------------------------------------------------------- EmptyState --- //

namespace {
constexpr int kEmptyIconSize = 52;
constexpr int kEmptyGlyphSize = 24;
}  // namespace

EmptyState::EmptyState(const QString &icon, const QString &title, const QString &hint, const QString &action, QWidget *parent, Options options)
    : QWidget(parent)
{
    setObjectName(QStringLiteral("EmptyState"));
    if (options.framed) {
        setAttribute(Qt::WA_StyledBackground, true);  // only a styled frame paints the dashed card
        setProperty("framed", true);
    }
    auto *outer = new QHBoxLayout(this);
    outer->setContentsMargins(16, options.topMargin, 16, options.framed ? 24 : 8);
    outer->setSpacing(0);
    auto *body = new QWidget(this);
    body->setObjectName(QStringLiteral("EmptyStateBody"));
    body->setMaximumWidth(options.maxWidth);
    auto *col = new QVBoxLayout(body);
    col->setContentsMargins(0, 0, 0, 0);
    col->setSpacing(0);

    // Each optional part carries its own gap, a box margin, so hiding a part never leaves stray spacing behind.
    m_iconBox = new QWidget(body);
    auto *il = new QVBoxLayout(m_iconBox);
    il->setContentsMargins(0, 0, 0, 10);
    m_icon = new QLabel(m_iconBox);
    m_icon->setObjectName(QStringLiteral("EmptyIcon"));
    m_icon->setFixedSize(kEmptyIconSize, kEmptyIconSize);
    m_icon->setAlignment(Qt::AlignCenter);
    il->addWidget(m_icon, 0, Qt::AlignHCenter);
    col->addWidget(m_iconBox);

    m_title = new QLabel(body);
    m_title->setObjectName(QStringLiteral("EmptyTitle"));
    m_title->setFont(theme::font(16, 700));
    m_title->setWordWrap(true);
    m_title->setAlignment(Qt::AlignHCenter | Qt::AlignTop);
    col->addWidget(m_title);

    m_hint = new QLabel(body);
    m_hint->setObjectName(QStringLiteral("EmptyHint"));
    m_hint->setFont(theme::font(13.5));
    m_hint->setWordWrap(true);
    m_hint->setAlignment(Qt::AlignHCenter | Qt::AlignTop);
    m_hint->setContentsMargins(0, 10, 0, 0);
    col->addWidget(m_hint);

    m_buttonBox = new QWidget(body);
    auto *bl = new QVBoxLayout(m_buttonBox);
    bl->setContentsMargins(0, 12 - ambient::FacePushButton::RING, 0, 0);
    bl->setSpacing(0);
    auto *key = new ambient::FacePushButton(QString(), m_buttonBox);
    key->setFace(34);
    key->setLabelSize(13, 18);
    m_button = key;
    m_button->setObjectName(QStringLiteral("EmptyAction"));
    connect(m_button, &QPushButton::clicked, this, &EmptyState::actionClicked);
    bl->addWidget(m_button, 0, Qt::AlignHCenter);
    col->addWidget(m_buttonBox);

    // Stretch on both sides and a large stretch on the body: it takes up to maxWidth and stays centred in any width.
    outer->addStretch(1);
    outer->addWidget(body, 20, Qt::AlignTop);
    outer->addStretch(1);
    // The disc's icon takes the room's colours.
    connect(&ambient::room(), &ambient::Room::changed, this, &EmptyState::paintIcon);
    setContent(icon, title, hint, action);
}

void EmptyState::paintIcon()
{
    if (!m_iconKind.isEmpty())
        m_icon->setPixmap(ambient::iconDisc(m_iconKind, kEmptyIconSize, kEmptyGlyphSize, devicePixelRatioF()));
}

void EmptyState::setContent(const QString &icon, const QString &title, const QString &hint, const QString &action, const QString &actionIcon)
{
    m_iconKind = icon;
    paintIcon();
    m_iconBox->setVisible(!icon.isEmpty());
    m_title->setText(title);
    m_title->setVisible(!title.isEmpty());
    m_hint->setText(hint);
    m_hint->setVisible(!hint.isEmpty());
    auto *key = static_cast<ambient::FacePushButton *>(m_button);
    key->setText(action);
    key->setIconKind(actionIcon.isEmpty() ? QString() : ambient::kindOf(actionIcon));
    key->setFixedSize(key->sizeHint());
    m_buttonBox->setVisible(!action.isEmpty());
}

// ---------------------------------------------------------------------------- ListSkeleton --- //

ListSkeleton::ListSkeleton(const QString &text, QWidget *parent) : QWidget(parent), m_text(text)
{
    setAttribute(Qt::WA_TransparentForMouseEvents, true);
    m_timer = new QTimer(this);
    m_timer->setInterval(16);
    connect(m_timer, &QTimer::timeout, this, [this] {
        m_angle = (m_angle + 7) % 360;
        update(QRect(0, 0, 60, 40));
    });
}

QSize ListSkeleton::sizeHint() const
{
    return {320, 40 + 3 * 50};
}

void ListSkeleton::showEvent(QShowEvent *event)
{
    m_timer->start();
    QWidget::showEvent(event);
}

void ListSkeleton::hideEvent(QHideEvent *event)
{
    m_timer->stop();
    QWidget::hideEvent(event);
}

void ListSkeleton::paintEvent(QPaintEvent *)
{
    // The design: the ring and the line, then rows of a dark disc and two bars, each pair a different length.
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    constexpr double kLeft = 24;
    ambient::paintSpinner(&p, QRectF(kLeft, 11, 18, 18), 2.5, m_angle);
    p.setFont(theme::font(14, 600));
    p.setPen(QColor(0xD3, 0xD6, 0xDB));
    p.drawText(QRectF(kLeft + 28, 0, width() - kLeft - 28, 40), Qt::AlignVCenter | Qt::AlignLeft, m_text);
    static constexpr int kTop[3] = {180, 150, 200};
    static constexpr int kSub[3] = {120, 170, 110};
    p.setPen(Qt::NoPen);
    for (int i = 0; i < 3; ++i) {
        const double y = 58 + i * 50;
        p.setBrush(QColor(0x15, 0x16, 0x1A));
        p.drawEllipse(QRectF(kLeft, y, 32, 32));
        p.drawRoundedRect(QRectF(kLeft + 44, y + 4, kTop[i], 10), 5, 5);
        p.setBrush(QColor(0x10, 0x11, 0x14));
        p.drawRoundedRect(QRectF(kLeft + 44, y + 20, kSub[i], 8), 4, 4);
    }
}

// -------------------------------------------------------------------- carousel paddles, fade --- //

namespace {

const auto kRowPaddlesName = QStringLiteral("row_paddles");
constexpr int kEdgeFadeWidth = 40;

// A 40 px APP_BG gradient over the right edge of a carousel viewport: content runs under it instead of being cut off.
class EdgeFade : public QWidget {
public:
    explicit EdgeFade(QWidget *parent) : QWidget(parent)
    {
        setAttribute(Qt::WA_TransparentForMouseEvents, true);
        setFocusPolicy(Qt::NoFocus);
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        QLinearGradient g(0, 0, width(), 0);
        QColor c0(theme::APP_BG);
        c0.setAlpha(0);
        g.setColorAt(0.0, c0);
        g.setColorAt(1.0, QColor(theme::APP_BG));
        p.fillRect(QRectF(rect()), g);
    }
};

}  // namespace

RowPaddles::RowPaddles(QScrollArea *scroll, std::optional<int> cardWidth, bool hideScrollbar, bool fade, int inset)
    : QObject(scroll), m_scroll(scroll), m_content(scroll->widget()), m_card(cardWidth), m_inset(inset)
{
    setObjectName(kRowPaddlesName);
    if (hideScrollbar)
        scroll->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    if (fade)
        m_fade = new EdgeFade(m_content);
    m_left = makePaddle("chevron_left", -1);
    m_right = makePaddle("chevron", 1);
    m_hover = scroll->underMouse();
    QScrollBar *bar = scroll->horizontalScrollBar();
    connect(bar, &QScrollBar::valueChanged, this, [this] { sync(); });
    connect(bar, &QScrollBar::rangeChanged, this, [this] { sync(); });
    scroll->installEventFilter(this);
    scroll->viewport()->installEventFilter(this);
    m_content->installEventFilter(this);
    refresh();
}

QAbstractButton *RowPaddles::makePaddle(const char *kind, int direction)
{
    // The design's 48 px white key with the room's chevron.
    auto *b = new ambient::FaceButton(QString::fromLatin1(kind), kFace, m_content);
    b->setObjectName(QStringLiteral("RowPaddle"));
    b->setFocusPolicy(Qt::NoFocus);
    b->setCursor(Qt::PointingHandCursor);
    b->setGlyph(22);
    b->setToolTip(direction < 0 ? QStringLiteral("Scroll left") : QStringLiteral("Scroll right"));
    b->setFixedSize(kSize, kSize);
    connect(b, &QPushButton::clicked, this, [this, direction] { page(direction); });
    b->hide();
    return b;
}

void RowPaddles::page(int direction)
{
    QScrollBar *bar = m_scroll->horizontalScrollBar();
    const int width = m_scroll->viewport()->width();
    const int card = cardPitch();
    const int step = card ? qMax(card, width - card) : qMax(1, static_cast<int>(width * 0.8));
    motion::animateBar(bar, motion::scrollTarget(bar) + direction * step);
}

int RowPaddles::cardPitch() const
{
    if (m_card && *m_card)
        return *m_card;
    QWidget *inner = m_scroll->widget();
    QLayout *layout = inner ? inner->layout() : nullptr;
    if (!layout)
        return 0;
    for (int i = 0; i < layout->count(); ++i) {
        QWidget *w = layout->itemAt(i)->widget();
        if (w && !w->isHidden() && w->width() > 0)
            return w->width() + qMax(0, layout->spacing());
    }
    return 0;
}

void RowPaddles::setCenterY(std::optional<int> y)
{
    m_centerY = y;
    refresh();
}

void RowPaddles::refresh()
{
    place();
    raiseChrome();
    sync();
}

bool RowPaddles::eventFilter(QObject *watched, QEvent *event)
{
    const QEvent::Type t = event->type();
    if (watched == m_scroll) {
        if (t == QEvent::Enter) {
            m_hover = true;
            sync();
        } else if (t == QEvent::Leave) {
            m_hover = false;
            sync();
        } else if (t == QEvent::Resize || t == QEvent::Show) {
            refresh();
        }
    } else if (watched == m_content) {
        if (t == QEvent::ChildAdded)  // a new card: stay on top of it
            raiseChrome();
    } else if (t == QEvent::Resize) {  // the viewport
        refresh();
    }
    return false;
}

void RowPaddles::raiseChrome()
{
    if (m_fade)
        m_fade->raise();
    m_left->raise();
    m_right->raise();
}

void RowPaddles::place()
{
    const QWidget *vp = m_scroll->viewport();
    const int left = m_scroll->horizontalScrollBar()->value();
    const int cy = m_centerY.value_or(vp->height() / 2);
    m_left->move(left + m_inset, cy - kSize / 2);
    m_right->move(left + vp->width() - m_inset - kSize, cy - kSize / 2);
    if (m_fade)
        m_fade->setGeometry(left + vp->width() - kEdgeFadeWidth, 0, kEdgeFadeWidth, vp->height());
}

void RowPaddles::sync()
{
    place();
    const QScrollBar *bar = m_scroll->horizontalScrollBar();
    const bool canLeft = bar->value() > bar->minimum();
    const bool canRight = bar->value() < bar->maximum();
    m_left->setVisible(m_hover && canLeft);
    m_right->setVisible(m_hover && canRight);
    if (m_fade)
        m_fade->setVisible(canRight);
}

RowPaddles *attachRowPaddles(QScrollArea *scroll, std::optional<int> cardWidth, bool hideScrollbar, bool fade, int inset)
{
    if (auto *existing = scroll->findChild<RowPaddles *>(kRowPaddlesName, Qt::FindDirectChildrenOnly)) {
        if (cardWidth)
            existing->setCardWidth(cardWidth);
        return existing;
    }
    return new RowPaddles(scroll, cardWidth, hideScrollbar, fade, inset);
}
