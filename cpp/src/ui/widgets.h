#pragma once
// Shared composite widgets built from theme tokens (see DESIGN.md).
//
// - EmptyState: the one composition for every "nothing here, no results, couldn't load" moment.
// - attachRowPaddles: carousel chrome for a horizontal scroll area, hover paddles and a right-edge fade.
// - SolidContent and SolidScrollBar: what lets a scroll area move at the screen's rate, because Qt moves pixels
//   instead of repainting.

#include <QObject>
#include <QScrollBar>
#include <QString>
#include <QWidget>

#include <optional>

class QLabel;
class QAbstractButton;
class QPushButton;
class QScrollArea;
class QTimer;

// What a scroll area moves, on a solid colour. Qt moves an opaque widget by moving its pixels and painting only the strip
// that came into view; a transparent one repaints all of it, and every widget behind it, on every scroll step.
//
// That also takes nothing lying over the area: not a sibling of its viewport, not a sibling of anything above it. A widget
// in the way, even an invisible one like a window resize grip, turns every step back into a full repaint. A child of this
// widget is no problem (see RowPaddles).
class SolidContent : public QWidget {
    Q_OBJECT
public:
    explicit SolidContent(const QString &background, QWidget *parent = nullptr);

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    const QString &m_background;  // a theme token: it follows the accent if it's one that does
};

// A vertical bar that paints its own background, so its repaints don't repaint every widget behind it, and that only
// repaints when a scroll step moves its handle to another pixel: one in dozens on a long list.
class SolidScrollBar : public QScrollBar {
    Q_OBJECT
public:
    SolidScrollBar(const QString &background, QWidget *parent);

protected:
    void showEvent(QShowEvent *event) override;
    void changeEvent(QEvent *event) override;
    void sliderChange(SliderChange change) override;
    void resizeEvent(QResizeEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    int handlePosition() const;

    const QString &m_background;
    int m_handleY = 0;
};

// An icon tile, a title, a hint and an optional action, centred. Swap the whole composition with setContent instead of
// building a new widget. framed adds the dashed card, for inside a row and not a whole page.
class EmptyState : public QWidget {
    Q_OBJECT
public:
    struct Options {
        bool framed = false;
        int topMargin = 48;  // the gap above the icon: 48 for a page, less in a row
        int maxWidth = 380;
    };

    explicit EmptyState(const QString &icon = QStringLiteral("info"), const QString &title = {}, const QString &hint = {}, const QString &action = {},
                        QWidget *parent = nullptr, Options options = Options());

    // An empty icon means no disc; an empty hint or action hides it. actionIcon: the action key's icon, the design's kind.
    void setContent(const QString &icon, const QString &title, const QString &hint = {}, const QString &action = {}, const QString &actionIcon = {});
    QPushButton *button() const { return m_button; }
    QLabel *titleLabel() const { return m_title; }
    QLabel *hintLabel() const { return m_hint; }

signals:
    void actionClicked();

private:
    void paintIcon();

    QString m_iconKind;
    QWidget *m_iconBox;
    QLabel *m_icon;
    QLabel *m_title;
    QLabel *m_hint;
    QWidget *m_buttonBox;
    QPushButton *m_button;
};

// The design's channel-list loading state: a busy ring and "Loading channels…" over three placeholder rows. Animates only while visible.
class ListSkeleton : public QWidget {
    Q_OBJECT
public:
    explicit ListSkeleton(const QString &text, QWidget *parent = nullptr);
    QSize sizeHint() const override;

protected:
    void paintEvent(QPaintEvent *event) override;
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;

private:
    QString m_text;
    QTimer *m_timer;
    int m_angle = 0;
};

// Hover paddles and a right-edge fade for one horizontal carousel, a QObject child of the scroll area.
//
// Two round buttons overlaid on the viewport, shown only while the pointer is over the carousel and only toward a side that
// can still scroll, never in the Tab chain. A click glides by one viewport minus one card, so the card cut off at the edge
// becomes the first one; repeated clicks accumulate.
//
// Both ride on the scrolled content and step back as it moves, staying put on screen. As siblings over the viewport, they
// would stop Qt moving the content's pixels (see SolidContent).
class RowPaddles : public QObject {
    Q_OBJECT
public:
    static constexpr int kFace = 48;                       // the white key
    static constexpr int kSize = kFace + 2 * 5;            // its widget, with the hover halo's ring (ambient::FaceButton::RING)

    RowPaddles(QScrollArea *scroll, std::optional<int> cardWidth, bool hideScrollbar, bool fade, int inset);

    void page(int direction);  // -1 left, +1 right
    int cardPitch() const;     // cardWidth if given, else measured from the first visible widget, 0 if unknown
    void setCardWidth(std::optional<int> px) { m_card = px; }
    void setCenterY(std::optional<int> y);  // from the viewport top; nothing means the viewport's middle
    void refresh();
    // The photograph bench's window is clipped to a pixel, so the real pointer never enters it: it says the pointer is over it.
    void setHoverForTests(bool hover)
    {
        m_hover = hover;
        sync();
    }

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;

private:
    QAbstractButton *makePaddle(const char *kind, int direction);
    void raiseChrome();
    void place();
    void sync();

    QScrollArea *m_scroll;
    QWidget *m_content;
    QWidget *m_fade = nullptr;
    QAbstractButton *m_left;
    QAbstractButton *m_right;
    std::optional<int> m_card;
    std::optional<int> m_centerY;
    int m_inset;
    bool m_hover;
};

// Gives a carousel (its widget already set) hover paddles and a right-edge fade and, by default, hides its scroll bar.
// cardWidth is the card pitch used for paging, measured when empty. A second call returns the existing controller. Pair with
// motion::installSmoothScroll(scroll, Qt::Horizontal) for eased tilt and Shift-wheel scrolling.
RowPaddles *attachRowPaddles(QScrollArea *scroll, std::optional<int> cardWidth = std::nullopt, bool hideScrollbar = true, bool fade = true, int inset = 8);
