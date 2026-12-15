#include "ui/multi_screen.h"

#include "ui/ambient.h"
#include "ui/theme.h"
#include "ui/video_container.h"

#include <QApplication>
#include <QDragEnterEvent>
#include <QMimeData>
#include <QMouseEvent>
#include <QPainter>

#include <cmath>

namespace {

// The drop target's highlight: the room's gradient, faint, over the screen a dropped channel would land on, with a ring and a label.
class DropHint : public QWidget {
public:
    explicit DropHint(QWidget *parent) : QWidget(parent)
    {
        setAttribute(Qt::WA_TransparentForMouseEvents, true);
        hide();
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        const QRectF box = QRectF(rect()).adjusted(1.5, 1.5, -1.5, -1.5);
        QLinearGradient fill = ambient::room().gradient(box);
        QColor a = ambient::room().a(), b = ambient::room().b();
        a.setAlphaF(0.28f);
        b.setAlphaF(0.28f);
        fill.setColorAt(0, a);
        fill.setColorAt(1, b);
        p.setPen(QPen(QBrush(ambient::room().gradient(box)), 3));
        p.setBrush(fill);
        p.drawRoundedRect(box, 10, 10);
        p.setPen(Qt::white);
        p.setFont(theme::font(18, 700));
        p.drawText(rect(), Qt::AlignCenter, QStringLiteral("Watch here"));
    }
};

}  // namespace

MultiScreen::MultiScreen(VideoContainer *primary, QWidget *parent) : QWidget(parent), m_primary(primary)
{
    setObjectName(QStringLiteral("MultiScreen"));
    setAcceptDrops(true);
    primary->setParent(this);
    m_dropHint = new DropHint(this);
}

void MultiScreen::setSecond(VideoContainer *second)
{
    m_second = second;
    second->setParent(this);
    second->setVisible(m_dual);
    m_dropHint->raise();
    place();
}

void MultiScreen::setDual(bool on)
{
    if (on == m_dual || (on && !m_second))
        return;
    m_dual = on;
    // A press anywhere on a screen, on its controls too, picks it: they take the press themselves, so watch the whole app while two show.
    if (on)
        qApp->installEventFilter(this);
    else
        qApp->removeEventFilter(this);
    m_second->setVisible(on);
    if (!on)
        setSelected(0);
    place();
    update();
}

void MultiScreen::setSelected(int screen)
{
    screen = (m_dual && screen == 1) ? 1 : 0;
    if (screen == m_selected)
        return;
    m_selected = screen;
    update();
    emit selectedChanged(screen);
}

void MultiScreen::setImmersive(bool on)
{
    if (on == m_immersive)
        return;
    m_immersive = on;
    place();
    update();
}

int MultiScreen::heightFor(int width)
{
    return static_cast<int>(std::lrint(((width - GAP) / 2 - 2 * RING) * 9.0 / 16.0)) + 2 * RING;
}

QRect MultiScreen::slotRect(int screen) const
{
    if (!m_dual)
        return screen == 0 ? rect() : QRect();
    // Two 16:9 slots, ring included, side by side and centred: as wide as half the area allows, as tall as the area allows.
    const int gap = m_immersive ? 0 : GAP;
    const int ring = RING;
    int w = (width() - gap) / 2;
    int h = static_cast<int>(std::lrint((w - 2 * ring) * 9.0 / 16.0)) + 2 * ring;
    const int room = qMax(2 * ring + 1, height());
    if (h > room) {
        h = room;
        w = static_cast<int>(std::lrint((h - 2 * ring) * 16.0 / 9.0)) + 2 * ring;
    }
    const int left = (width() - (2 * w + gap)) / 2;
    const int top = qMax(0, (height() - h) / 2);
    return QRect(left + screen * (w + gap), top, w, h);
}

void MultiScreen::place()
{
    if (!m_dual) {
        m_primary->setGeometry(rect());
        return;
    }
    m_primary->setGeometry(slotRect(0).adjusted(RING, RING, -RING, -RING));
    m_second->setGeometry(slotRect(1).adjusted(RING, RING, -RING, -RING));
}

void MultiScreen::resizeEvent(QResizeEvent *event)
{
    QWidget::resizeEvent(event);
    place();
}

void MultiScreen::paintEvent(QPaintEvent *)
{
    if (!m_dual)
        return;
    // Each screen on black in its slot; the selected one ringed in the room's gradient, the other in a faint hairline.
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    for (int screen = 0; screen < 2; ++screen) {
        const QRectF box = QRectF(slotRect(screen)).adjusted(RING / 2.0, RING / 2.0, -RING / 2.0, -RING / 2.0);
        if (screen == m_selected)
            p.setPen(QPen(QBrush(ambient::room().gradient(box)), RING));
        else
            p.setPen(QPen(QColor(255, 255, 255, 34), 1));
        p.setBrush(Qt::NoBrush);
        p.drawRoundedRect(box, 4, 4);
    }
}

bool MultiScreen::eventFilter(QObject *watched, QEvent *event)
{
    if (m_dual && event->type() == QEvent::MouseButtonPress && watched->isWidgetType()) {
        auto *widget = static_cast<QWidget *>(watched);
        if (widget == m_second || m_second->isAncestorOf(widget))
            setSelected(1);
        else if (widget == m_primary || m_primary->isAncestorOf(widget))
            setSelected(0);
    }
    return QWidget::eventFilter(watched, event);
}

int MultiScreen::dropTarget(const QPoint &pos) const
{
    if (m_dual)
        return pos.x() >= slotRect(1).left() ? 1 : 0;
    return pos.x() >= width() / 2 ? 1 : 0;
}

void MultiScreen::showDropHint(int screen)
{
    QRect where;
    if (m_dual)
        where = slotRect(screen);
    else
        where = screen == 0 ? QRect(0, 0, width() / 2, height()) : QRect(width() / 2, 0, width() - width() / 2, height());
    m_dropHint->setGeometry(where);
    m_dropHint->show();
    m_dropHint->raise();
}

void MultiScreen::dragEnterEvent(QDragEnterEvent *event)
{
    if (!event->mimeData()->hasFormat(QLatin1String(MIME_STREAM))) {
        event->ignore();
        return;
    }
    event->acceptProposedAction();
    showDropHint(dropTarget(event->position().toPoint()));
}

void MultiScreen::dragMoveEvent(QDragMoveEvent *event)
{
    if (!event->mimeData()->hasFormat(QLatin1String(MIME_STREAM))) {
        event->ignore();
        return;
    }
    event->acceptProposedAction();
    showDropHint(dropTarget(event->position().toPoint()));
}

void MultiScreen::dragLeaveEvent(QDragLeaveEvent *event)
{
    m_dropHint->hide();
    QWidget::dragLeaveEvent(event);
}

void MultiScreen::dropEvent(QDropEvent *event)
{
    m_dropHint->hide();
    bool ok = false;
    const qint64 id = event->mimeData()->data(QLatin1String(MIME_STREAM)).toLongLong(&ok);
    if (!ok) {
        event->ignore();
        return;
    }
    event->acceptProposedAction();
    emit streamDropped(id, dropTarget(event->position().toPoint()));
}
