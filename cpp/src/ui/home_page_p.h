#pragma once
// The Home page's own widgets, apart from HomePage so moc sees the ones with signals.

#include "ui/home_page.h"
#include "ui/ambient.h"
#include "ui/icons.h"
#include "ui/motion.h"
#include "ui/theme.h"

#include <QAbstractButton>
#include <QButtonGroup>
#include <QEvent>
#include <QFrame>
#include <QLinearGradient>
#include <QPainter>
#include <QPen>
#include <QTimer>
#include <QPainterPath>
#include <QPixmap>
#include <QScrollArea>
#include <QWidget>

#include <cmath>
#include <optional>
#include <utility>

class QLabel;
class QProgressBar;
class QPushButton;
class QVBoxLayout;

// A header link: a word, dim until it's the current page. kind is unused: the links have no icons any more.
class NavButton : public QPushButton {
public:
    static constexpr int UNDERLINE_Y = 45;  // the current page's line, 8 px under the word in a 56 px header

    NavButton(const QString &kind, const QString &label)
    {
        Q_UNUSED(kind);
        setText(label);
        setObjectName(QStringLiteral("NavButton"));
        setCheckable(true);
        setCursor(Qt::PointingHandCursor);
        setAttribute(Qt::WA_Hover, true);
        setFixedHeight(56);
        // As wide as the word in bold, so the current page's weight never moves the links.
        setFixedWidth(QFontMetrics(theme::font(15, 700)).horizontalAdvance(label) + 2);
    }

    void setCollapsed(bool) {}

protected:
    // Painted here rather than by the style sheet: the variable font's weight axis follows the state exactly.
    void paintEvent(QPaintEvent *) override
    {
        QPainter painter(this);
        painter.setRenderHint(QPainter::Antialiasing, true);
        const bool on = isChecked();
        const bool hot = underMouse() || theme::focusVisible(this);
        painter.setFont(theme::font(15, on ? 700 : 500));
        painter.setPen(QColor(!isEnabled() ? theme::TEXT_DISABLED : (on || hot) ? theme::TEXT_HI : theme::TEXT_SOFT));
        painter.drawText(rect(), Qt::AlignCenter, text());
        if (theme::focusVisible(this)) {
            painter.setPen(QPen(QColor(theme::FACE), 2));
            painter.setBrush(Qt::NoBrush);
            painter.drawRoundedRect(QRectF(rect()).adjusted(-4, 14, 4, -14).adjusted(5, 1, -5, -1), 6, 6);
        }
    }
};

// The current page's underline: a 2 px line in the room's first colour under the current link, one widget behind the links that glides
// to whichever is checked.
//
// It starts moving on mouse press (the page switches on release, about 0.1 s later, and by then the glide is mostly done) and drifts back
// if the press is released off the button. Placed from the frame's time, so a slow frame never makes it lag behind. It follows its entry
// through layout changes, and hides while no entry is checked.
class NavPill : public QWidget {
public:
    NavPill(QWidget *bar, QButtonGroup *group) : QWidget(bar), m_group(group)
    {
        setAttribute(Qt::WA_TransparentForMouseEvents, true);
        m_glide = new motion::ClockAnimation(this, 210, [this](double k) { place(k); }, {}, motion::outQuart);
        connect(group, &QButtonGroup::buttonToggled, this, [this](QAbstractButton *button, bool checked) { onToggled(button, checked); });
        connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
        const QList<QAbstractButton *> buttons = group->buttons();
        for (QAbstractButton *button : buttons) {
            button->installEventFilter(this);
            connect(button, &QAbstractButton::pressed, this, [this, button] { glideTo(button); });
            connect(button, &QAbstractButton::released, this, [this] { QTimer::singleShot(0, this, [this] { settle(); }); });
        }
        hide();
    }

protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (watched == m_target && (event->type() == QEvent::Move || event->type() == QEvent::Resize) && !m_glide->running())
            setGeometry(m_target->geometry());  // a glide reads the target live
        return false;
    }

    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(Qt::NoPen);
        p.setBrush(ambient::room().a());
        p.drawRoundedRect(QRectF(0, NavButton::UNDERLINE_Y, width(), 2), 1, 1);
    }

private:
    friend class HomePageProbe;
    void onToggled(QAbstractButton *button, bool checked)
    {
        if (checked) {
            glideTo(button);
        } else if (button == m_target && !m_group->checkedButton()) {
            m_glide->stop();
            m_target = nullptr;
            hide();
        }
    }

    // After a release: back to the checked entry if the press didn't become a click.
    void settle()
    {
        QAbstractButton *checked = m_group->checkedButton();
        if (checked && checked != m_target)
            glideTo(checked);
    }

    void glideTo(QAbstractButton *button)
    {
        if (button == m_target && isVisible())
            return;  // already there, or on its way
        QAbstractButton *previous = std::exchange(m_target, button);
        if (!previous || !isVisible() || !window()->isVisible()) {
            m_glide->stop();
            setGeometry(button->geometry());
            show();
            lower();
            return;
        }
        m_from = geometry();
        m_glide->start();
    }

    void place(double k)
    {
        const QRect end = m_target->geometry();
        const auto mix = [k](int a, int b) { return static_cast<int>(std::lrint(a + (b - a) * k)); };
        setGeometry(QRect(mix(m_from.x(), end.x()), mix(m_from.y(), end.y()), mix(m_from.width(), end.width()), mix(m_from.height(), end.height())));
    }

    QButtonGroup *m_group;
    QAbstractButton *m_target = nullptr;
    QRect m_from;
    motion::ClockAnimation *m_glide;
};

// Stands in for the content page while the sidebar folds. Laying a page out and repainting it at every step takes 5-14 ms a frame; this is
// two pictures of it, at its wide and its narrow layout, moving with the sidebar's edge, one fading into the other midway. What sits on
// the left is the same in both and just slides along; what stretches changes shape in that moment. pins, rects in the parent, stay put:
// what's anchored to the page's right edge doesn't move as the page folds.
//
// The real page has its final size from the start, under the cover. Both pictures stay valid when the fold reverses midway, as nothing
// here depends on the time: setEdge says where the sidebar's edge is.
class FoldCover : public QWidget {
public:
    FoldCover(QWidget *parent, QPixmap wide, QPixmap narrow, int wideEdge, int narrowEdge, const QList<QRect> &pins)
        : QWidget(parent), m_wide(std::move(wide)), m_narrow(std::move(narrow)), m_wideEdge(wideEdge), m_span(narrowEdge - wideEdge), m_edge(narrowEdge)
    {
        setAttribute(Qt::WA_OpaquePaintEvent, true);
        setAttribute(Qt::WA_TransparentForMouseEvents, true);
        setFocusPolicy(Qt::NoFocus);
        setGeometry(wideEdge, 0, parent->width() - wideEdge, parent->height());
        for (const QRect &rect : pins) {
            const QRect at = rect.translated(-wideEdge, 0);
            m_pins.append({at.topLeft(), pin(m_wide, at), pin(m_narrow, at.translated(-m_span, 0))});
        }
    }

    void setEdge(int edge)
    {
        m_edge = edge;
        const int x = edge - m_wideEdge;
        update(x, 0, width() - x, height());
    }

protected:
    void paintEvent(QPaintEvent *) override
    {
        const int x = m_edge - m_wideEdge;
        // A short fade: two pictures of something that differs show as a double image.
        const double narrow = qBound(0.0, (static_cast<double>(x) / m_span - 0.3) / 0.4, 1.0);
        QPainter p(this);
        p.drawPixmap(x, 0, m_wide);
        p.setOpacity(narrow);
        p.drawPixmap(x, 0, m_narrow);
        for (const Pin &pinned : std::as_const(m_pins)) {
            p.setOpacity(1.0);
            p.drawPixmap(pinned.at, pinned.wide);
            p.setOpacity(narrow);
            p.drawPixmap(pinned.at, pinned.narrow);
        }
    }

private:
    static constexpr int PIN_RAMP = 96;  // px over which a pin's left end blends into what slides under it

    // rect of picture, fading in over its left end.
    static QPixmap pin(const QPixmap &picture, const QRect &rect)
    {
        const double dpr = picture.devicePixelRatio();
        QPixmap out(static_cast<int>(std::lrint(rect.width() * dpr)), static_cast<int>(std::lrint(rect.height() * dpr)));
        out.setDevicePixelRatio(dpr);
        out.fill(Qt::transparent);
        QPainter p(&out);
        p.drawPixmap(0, 0, picture, static_cast<int>(std::lrint(rect.x() * dpr)), static_cast<int>(std::lrint(rect.y() * dpr)), out.width(), out.height());
        p.setCompositionMode(QPainter::CompositionMode_DestinationIn);
        QLinearGradient ramp(0, 0, PIN_RAMP, 0);
        ramp.setColorAt(0.0, Qt::transparent);
        ramp.setColorAt(1.0, Qt::black);
        p.fillRect(QRectF(0, 0, rect.width(), rect.height()), QBrush(ramp));
        p.end();
        return out;
    }

    struct Pin {
        QPoint at;
        QPixmap wide;
        QPixmap narrow;
    };
    QPixmap m_wide;
    QPixmap m_narrow;
    int m_wideEdge;
    int m_span;
    int m_edge;
    QList<Pin> m_pins;
};

namespace home {

// A frame that emits clicked on a left-click release inside its bounds, or on Enter or Space when it has keyboard focus: Tab-reachable,
// so every card, tile and link on these pages works without a mouse. Its state shows to QSS as :hover, theme's keyboard-only
// focusVisible="true" and a dynamic down="true" while the button is held inside it; subclasses that paint themselves override
// stateChanged.
class Clickable : public QFrame {
    Q_OBJECT
public:
    explicit Clickable(const QString &objectName, QWidget *parent = nullptr);
    bool hasKbFocus() const;  // focused, and reached by keyboard

signals:
    void clicked();

protected:
    void setDown(bool down);
    virtual void stateChanged() {}
    void enterEvent(QEnterEvent *event) override;
    void leaveEvent(QEvent *event) override;
    void focusInEvent(QFocusEvent *event) override;
    void focusOutEvent(QFocusEvent *event) override;
    void mousePressEvent(QMouseEvent *event) override;
    void mouseMoveEvent(QMouseEvent *event) override;
    void mouseReleaseEvent(QMouseEvent *event) override;
    void keyPressEvent(QKeyEvent *event) override;

    bool m_pressed = false;
    bool m_down = false;
    bool m_hovered = false;
};

// A one-line display title that fits its width: the largest size from maxPx down to minPx that fits, elided below that. Its height is
// the design's line box for maxPx, with room for the descenders, and the baseline stays put as the size shrinks, so a long name never
// moves what follows.
class FitTitle : public QWidget {
public:
    FitTitle(double minPx, double maxPx, int weight, double width, double trackingEm, double lineRatio, QWidget *parent = nullptr);
    void setText(const QString &text);
    const QString &text() const { return m_text; }
    int overhang() const { return m_overhang; }  // how far the box reaches below the design's line box

protected:
    void paintEvent(QPaintEvent *event) override;
    void resizeEvent(QResizeEvent *event) override;

private:
    void fit();

    QString m_text;
    QString m_shown;
    double m_min;
    double m_max;
    int m_weight;
    double m_width;
    double m_tracking;
    QFont m_font;
    double m_baseline = 0;
    int m_overhang = 0;
};

// The hero's progress: a 3 px track, the room's gradient up to now and a white-ringed knob.
class HeroProgress : public QWidget {
public:
    explicit HeroProgress(QWidget *parent = nullptr);
    void setFraction(double fraction);

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    double m_fraction = 0.0;
};

// The hero's picture on the right: the featured channel's two lights, its mark on a disc and "Channel N". Rendered once per size, dpr,
// channel and logo, so a repaint is one blit.
class HeroArt : public QWidget {
public:
    explicit HeroArt(QWidget *parent = nullptr);
    void setItem(const std::optional<QString> &name, const QString &caption);
    void setLogo(const QPixmap &pixmap);

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    const QPixmap &art();
    std::optional<QString> m_name;
    QString m_caption;
    QPixmap m_logo;  // null: none
    QPixmap m_artPm;
    QString m_artKey;
};

// The Home hero over the room's glow: "Live", the quality and "Featured now", the channel's name as a display title, the programme,
// its progress and three white keys on the left; the picture on the right. Presentation only.
class SpotlightHero : public QFrame {
    Q_OBJECT
public:
    explicit SpotlightHero(QWidget *parent = nullptr);
    void setFeatured(const std::optional<QString> &name, const QPixmap &logo, const QString &caption = {});
    void setQuality(const QString &quality);  // "4K", "FHD", "HD" or empty
    void setLogo(const QPixmap &logo);
    void setProgram(const QString &program, const QString &sub, std::optional<double> fraction, std::optional<qint64> start = {},
                    std::optional<qint64> end = {});
    bool hasContent() const { return m_hasContent; }

    ambient::FaceButton *watch = nullptr;
    ambient::FaceButton *fav = nullptr;
    ambient::FaceButton *guideBtn = nullptr;
    HeroArt *artCard = nullptr;
    FitTitle *title = nullptr;

signals:
    void watchClicked();
    void guideClicked();
    void favoriteClicked();

protected:
    void resizeEvent(QResizeEvent *event) override;

private:
    void syncArt();

    QString m_name;
    QPixmap m_logoPix;  // null: none yet
    bool m_hasContent = false;
    QWidget *m_live = nullptr;
    QLabel *m_eyebrow = nullptr;
    QLabel *m_quality = nullptr;
    QLabel *m_program = nullptr;
    QLabel *m_sub = nullptr;
    QWidget *m_progressRow = nullptr;
    QLabel *m_start = nullptr;
    QLabel *m_end = nullptr;
    QLabel *m_left = nullptr;
    HeroProgress *m_progress = nullptr;
    QWidget *m_textBlock = nullptr;
};

// A channel tile: the channel's picture (its two lights), "Live" and quality chips and its mark on a disc, with the name and a meta
// line (when it was watched, or its number) under it. Visual only, painted whole: the picture is composed once per size, dpr, logo or
// name into a pixmap shared through QPixmapCache, so hover, focus and press repaints are a blit and two lines of text.
class BackdropTile : public QWidget {
public:
    static constexpr int CAPTION_GAP = 12;  // picture to name
    static constexpr int CAPTION_H = 22;

    BackdropTile(const QString &name, const QString &quality, const QString &meta, QWidget *parent = nullptr);
    void setTileWidth(int width);  // the picture's width; it is 16:9
    void setBackdrop(const QPixmap &pixmap);
    bool hasBackdrop() const { return !m_pix.isNull(); }
    void setMeta(const QString &text);  // empty hides it
    void setState(bool hover, bool down, bool focus);

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    const QPixmap &art();
    QPixmap m_pix;
    QString m_name;
    QString m_quality;
    QString m_meta;
    QPixmap m_artPm;
    QString m_artKey;
    bool m_hover = false;
    bool m_tileDown = false;
    bool m_focus = false;
};

// A clickable carousel or grid tile: a BackdropTile mirroring this frame's hover, pressed and keyboard-focus state. Every shelf has the
// same pitch: the meta line lives in the tile's caption.
class TileCard : public Clickable {
public:
    explicit TileCard(BackdropTile *tile);
    BackdropTile *tile;
    Stream item;     // what a click opens, refreshed when the card is reused
    QString ident;   // itemIdent(item): an equal ident is an identical tile
    QString logoUrl; // re-requested on a skipped rebuild if it never landed

protected:
    void stateChanged() override;
};

// A shelf's title, display type, with an optional white "See all" key on the right.
class SectionHeader : public QWidget {
    Q_OBJECT
public:
    explicit SectionHeader(const QString &text, bool link = false);
    void setText(const QString &text);
    QLabel *title = nullptr;
    ambient::FaceButton *link = nullptr;

signals:
    void linkClicked();
};

// A playlist on Home: its letter on a disc, its name and where it comes from. The active one is lit in the room's first colour.
class PlaylistCard : public Clickable {
public:
    PlaylistCard(const QString &name, const QString &meta, bool active, QWidget *parent = nullptr);

protected:
    void stateChanged() override { update(); }
    void paintEvent(QPaintEvent *event) override;

private:
    QString m_name;
    QString m_meta;
    bool m_active;
};

// A grouped search result: logo or initials, name and meta, and LIVE for channels. selected marks the keyboard cursor (Up and Down in
// the search box, Enter opens it); rows are Tab-focusable too and open on Enter or Space.
class SearchRow : public QFrame {
    Q_OBJECT
public:
    SearchRow(const SearchHit &hit, bool selected, QWidget *parent = nullptr);
    void setLogo(const QPixmap &logo);
    QString key() const;  // the result's identity, stable across rebuilds of the list
    void setSelected(bool selected);
    void activate();
    QString logoUrl;  // a channel's real logo replaces the call-sign block once it's fetched

signals:
    void clicked(const home::SearchHit &hit);
    void focused(home::SearchRow *row);

protected:
    void mouseReleaseEvent(QMouseEvent *event) override;
    void keyPressEvent(QKeyEvent *event) override;
    void focusInEvent(QFocusEvent *event) override;
    void paintEvent(QPaintEvent *event) override;
    void enterEvent(QEnterEvent *event) override;
    void leaveEvent(QEvent *event) override;

private:
    SearchHit m_hit;
    QString m_name;
    QLabel *m_logoLabel = nullptr;  // a channel's disc; a category's or a playlist's is painted
    QLabel *m_hint = nullptr;       // "Enter to watch", on the selected channel
};

// The design's on/off switch, a 56 x 32 track (ambient::paintSwitch), in place of a QCheckBox, with the same boolean surface.
class ToggleSwitch : public QWidget {
    Q_OBJECT
public:
    explicit ToggleSwitch(bool checked = false, QWidget *parent = nullptr);
    bool isChecked() const { return m_checked; }
    void setChecked(bool checked);

signals:
    void toggled(bool checked);

protected:
    void mouseReleaseEvent(QMouseEvent *event) override;
    void keyPressEvent(QKeyEvent *event) override;
    void enterEvent(QEnterEvent *event) override;
    void leaveEvent(QEvent *event) override;
    void focusInEvent(QFocusEvent *event) override;
    void focusOutEvent(QFocusEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    static constexpr int RING = 5;  // px around the track for the hover halo and the focus ring, as a face keeps
    bool m_checked;
};

// A QScrollArea that announces viewport resizes: the Favorites grid's reflow hook.
class ResizeScroll : public QScrollArea {
    Q_OBJECT
public:
    using QScrollArea::QScrollArea;

signals:
    void resized();

protected:
    void resizeEvent(QResizeEvent *event) override;
};

// A horizontal shelf. Only real horizontal input scrolls it: a tilt wheel, a touchpad side-swipe, Shift and the wheel. A plain vertical
// wheel is ignored so it reaches the page, which must keep scrolling while the pointer is over a shelf, and shelves cover most of it.
class HScroll : public QScrollArea {
public:
    using QScrollArea::QScrollArea;

protected:
    void wheelEvent(QWheelEvent *event) override;
};

}  // namespace home
