#include "ui/titlebar.h"

#include "ui/ambient.h"
#include "ui/icons.h"
#include "ui/theme.h"

#include <QApplication>
#include <QEnterEvent>
#include <QHBoxLayout>
#include <QLabel>
#include <QMouseEvent>
#include <QPaintEvent>
#include <QPainter>

#include <windows.h>
#undef MONO_FONT  // wingdi.h's, not the theme's

WinButton::WinButton(const QString &kind, const QString &objectName, const std::optional<QString> &hoverColor)
{
    m_off = icons::winIcon(kind, kind == QLatin1String("close") ? theme::WIN_BTN_HI : theme::WIN_BTN, GLYPH);
    m_on = hoverColor ? icons::winIcon(kind, *hoverColor, GLYPH) : m_off;
    setObjectName(objectName);
    setIcon(m_off);
    setIconSize(QSize(GLYPH, GLYPH));
    // The native Windows caption-button footprint, full bar height and flush to the top-right corner. The design's 34x28
    // pills read too small next to every other app's chrome.
    setFixedSize(46, 40);
    setCursor(Qt::PointingHandCursor);
}

void WinButton::setKindIcon(const QIcon &off, const std::optional<QIcon> &on)
{
    m_off = off;
    m_on = on.value_or(off);
    // Keep the hover glyph if the swap happens under the pointer: the maximize button is still hovered right after a click.
    setIcon(underMouse() ? m_on : m_off);
}

void WinButton::enterEvent(QEnterEvent *event)
{
    setIcon(m_on);
    QPushButton::enterEvent(event);
}

void WinButton::leaveEvent(QEvent *event)
{
    setIcon(m_off);
    QPushButton::leaveEvent(event);
}

TitleBar::TitleBar(QWidget *parent) : QWidget(parent)
{
    setObjectName(QStringLiteral("TitleBar"));
    setAttribute(Qt::WA_OpaquePaintEvent, true);
    setFixedHeight(HEIGHT);
    // The room shows through the header: it paints the glow above the page, scrolled as far as the page is.
    connect(&ambient::room(), &ambient::Room::glowChanged, this, qOverload<>(&QWidget::update));
    connect(&ambient::room(), &ambient::Room::scrolled, this, qOverload<>(&QWidget::update));

    m_row = new QHBoxLayout(this);
    // Right margin 0, so the close button sits flush in the corner like a native caption button.
    m_row->setContentsMargins(56, 0, 0, 0);
    m_row->setSpacing(0);

    m_name = new QLabel(QStringLiteral("IPTV Player"));
    m_name->setObjectName(QStringLiteral("TitleAppName"));
    m_name->setFont(theme::display(21, 800, 100, -0.03));
    m_profile = new QLabel;
    m_profile->setObjectName(QStringLiteral("TitleProfile"));
    m_profile->setFont(theme::font(14, 400));
    auto *brand = new QHBoxLayout;
    brand->setContentsMargins(0, 0, 0, 0);
    brand->setSpacing(12);
    brand->addWidget(m_name, 0, Qt::AlignBaseline);
    brand->addWidget(m_profile, 0, Qt::AlignBaseline);
    m_row->addLayout(brand);
    m_row->addSpacing(40);
    m_navAt = m_row->count();
    m_row->addStretch(1);

    // Every glyph brightens under the pointer, and close turns white on red.
    m_btnMin = new WinButton(QStringLiteral("min"), QStringLiteral("WinMin"), theme::TEXT_HI);
    m_btnMax = new WinButton(QStringLiteral("max"), QStringLiteral("WinMax"), theme::TEXT_HI);
    m_btnClose = new WinButton(QStringLiteral("close"), QStringLiteral("WinClose"), theme::WHITE);
    m_btnMin->setToolTip(QStringLiteral("Minimize"));
    m_btnMax->setToolTip(QStringLiteral("Maximize"));
    m_btnClose->setToolTip(QStringLiteral("Close"));
    connect(m_btnMin, &QPushButton::clicked, this, &TitleBar::minimizeClicked);
    connect(m_btnMax, &QPushButton::clicked, this, &TitleBar::maximizeClicked);
    connect(m_btnClose, &QPushButton::clicked, this, &TitleBar::closeClicked);
    // Contiguous, like native caption buttons, along the window's top edge.
    auto *buttons = new QHBoxLayout;
    buttons->setContentsMargins(0, 0, 0, 0);
    buttons->setSpacing(0);
    buttons->addWidget(m_btnMin, 0, Qt::AlignTop);
    buttons->addWidget(m_btnMax, 0, Qt::AlignTop);
    buttons->addWidget(m_btnClose, 0, Qt::AlignTop);
    m_row->addSpacing(24);
    m_row->addLayout(buttons);
}

void TitleBar::setNav(QWidget *nav)
{
    m_row->insertWidget(m_navAt, nav, 0, Qt::AlignVCenter);
}

void TitleBar::setTrailing(QWidget *trailing)
{
    // After the stretch, before the gap and the caption buttons.
    m_row->insertWidget(m_row->count() - 2, trailing, 0, Qt::AlignVCenter);
}

void TitleBar::setProfile(const QString &name)
{
    m_profile->setText(name);
}

void TitleBar::setMaximized(bool maximized)
{
    const QString kind = maximized ? QStringLiteral("restore") : QStringLiteral("max");
    m_btnMax->setKindIcon(icons::winIcon(kind, theme::WIN_BTN, WinButton::GLYPH), icons::winIcon(kind, theme::TEXT_HI, WinButton::GLYPH));
    m_btnMax->setToolTip(maximized ? QStringLiteral("Restore") : QStringLiteral("Maximize"));
}

void TitleBar::refreshTheme() {}

void TitleBar::paintEvent(QPaintEvent *event)
{
    QPainter p(this);
    ambient::paintRoom(&p, this, event->rect(), QPoint(0, ambient::room().scrollY()));
}

// The drag starts once the pointer moves, as with a native title bar, not on the press: the OS move loop it hands the mouse to swallows the
// next click, so a double-click would never arrive, and a maximized window would restore on a mere click.
void TitleBar::mousePressEvent(QMouseEvent *event)
{
    if (event->button() == Qt::LeftButton)
        m_pressAt = event->globalPosition().toPoint();
    QWidget::mousePressEvent(event);
}

void TitleBar::mouseMoveEvent(QMouseEvent *event)
{
    if (m_pressAt && (event->buttons() & Qt::LeftButton)) {
        if ((event->globalPosition().toPoint() - *m_pressAt).manhattanLength() >= QApplication::startDragDistance()) {
            m_pressAt.reset();
            emit dragRequested();
        }
    }
    QWidget::mouseMoveEvent(event);
}

void TitleBar::mouseReleaseEvent(QMouseEvent *event)
{
    m_pressAt.reset();
    QWidget::mouseReleaseEvent(event);
}

void TitleBar::mouseDoubleClickEvent(QMouseEvent *event)
{
    if (event->button() == Qt::LeftButton) {
        m_pressAt.reset();
        emit doubleClicked();
    }
    QWidget::mouseDoubleClickEvent(event);
}

// -------------------------------------------------------------------------------- snapping --- //
namespace frameless {
namespace {
// What Aero Snap asks of a window: a sizable frame and a caption, with the buttons the snaps stand for. Only the first two are ever
// dropped again: the buttons are Qt's own for a frameless window too.
constexpr DWORD kSnapStyles = WS_THICKFRAME | WS_CAPTION;
constexpr DWORD kButtonStyles = WS_MAXIMIZEBOX | WS_MINIMIZEBOX | WS_SYSMENU;

DWORD styled(DWORD style, bool snappable)
{
    return snappable ? (style | kSnapStyles | kButtonStyles) : (style & ~kSnapStyles);
}
}  // namespace

void setSnappable(QWidget *window, bool on)
{
    const WId id = window->internalWinId();
    if (!id)
        return;
    const auto hwnd = reinterpret_cast<HWND>(id);
    const auto style = static_cast<DWORD>(GetWindowLongPtrW(hwnd, GWL_STYLE));
    if (styled(style, on) == style)
        return;
    SetWindowLongPtrW(hwnd, GWL_STYLE, static_cast<LONG_PTR>(styled(style, on)));
    // The frame is re-measured (WM_NCCALCSIZE), which keeps it at nothing.
    SetWindowPos(hwnd, nullptr, 0, 0, 0, 0, SWP_FRAMECHANGED | SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_NOACTIVATE);
}

bool handleMessage(void *message, qintptr *result, bool snappable)
{
    const MSG *msg = static_cast<const MSG *>(message);
    switch (msg->message) {
    case WM_NCCALCSIZE:
        // The whole window is client area: the sizable frame and caption the snap styles bring are never drawn.
        if (GetWindowLongPtrW(msg->hwnd, GWL_STYLE) & WS_THICKFRAME) {
            *result = 0;
            return true;
        }
        return false;
    case WM_GETMINMAXINFO:
        if (snappable) {
            // Maximized (the title bar dragged to the top, Win+Up), the window fills its monitor's work area, so the taskbar stays in
            // view; the default would be the whole monitor and the frame beyond it. Relative to the monitor's own top-left.
            MONITORINFO info{};
            info.cbSize = sizeof(info);
            if (GetMonitorInfoW(MonitorFromWindow(msg->hwnd, MONITOR_DEFAULTTONEAREST), &info)) {
                auto *mmi = reinterpret_cast<MINMAXINFO *>(msg->lParam);
                mmi->ptMaxPosition = {info.rcWork.left - info.rcMonitor.left, info.rcWork.top - info.rcMonitor.top};
                mmi->ptMaxSize = {info.rcWork.right - info.rcWork.left, info.rcWork.bottom - info.rcWork.top};
            }
        }
        return false;  // Qt adds the window's minimum and maximum sizes
    case WM_STYLECHANGING:
        // Qt sets the style itself when the window's flags or state change: keep the snap styles as they should be.
        if (msg->wParam == static_cast<WPARAM>(GWL_STYLE)) {
            auto *change = reinterpret_cast<STYLESTRUCT *>(msg->lParam);
            change->styleNew = styled(change->styleNew, snappable);
        }
        return false;
    default:
        return false;
    }
}
}  // namespace frameless
