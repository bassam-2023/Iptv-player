#pragma once
// Ambient: a dark room lit by two colours (DESIGN.md, "Ambient").
//
// The design's pair, orange A and blue B, lights the whole app: a soft glow behind every page (Room::paint), the lit row of what's
// playing, and the inside of every button, a white face whose icon is filled with an A-to-B gradient (icon, FaceButton). The pair is
// fixed: neither the channel that plays nor the accent colour changes it.
//
// Cheap by construction: the glow is a cached picture, rendered once per window size and page. Nothing here repaints per video frame.

#include <QAbstractButton>
#include <QPushButton>
#include <QColor>
#include <QElapsedTimer>
#include <QLinearGradient>
#include <QList>
#include <QObject>
#include <QPixmap>
#include <QString>
#include <QTimer>

#include <optional>

class QPainter;

namespace ambient {

// One soft light: an ellipse at (x, y) with radii (rx, ry), all fractions of the room box, in colour A (0) or B (1) at alpha, fading to
// nothing at stop of its radius: CSS's radial-gradient(rx ry at x y, colour, transparent stop).
struct Blob {
    double x;
    double y;
    double rx;
    double ry;
    int colour;
    double alpha;
    double stop;
};

// A page's lights. The room box is the window's width and height times the window's height: a long page's box is taller, so its glow
// sits where the design puts it.
struct Glow {
    QList<Blob> blobs;
    double height = 1.0;

    static Glow at(double x, double y, double k, double height = 1.0);  // the design's glowAt(x, y, k), x and y in percent
    static Glow live();    // the Live TV split view: four lights around the picture
    static Glow dialog();  // behind sign-in and the window-sized dialogs
    QString key() const;
};

class Room : public QObject {
    Q_OBJECT
public:
    // The room's two colours: always the design's pair, whatever plays and whatever the accent.
    QColor a() const { return m_a; }
    QColor b() const { return m_b; }

    void setGlow(const Glow &glow);  // the showing page's lights
    const Glow &glow() const { return m_glow; }

    // How far the showing page has scrolled: its glow scrolls with it, and the header, which paints the room above the page, follows.
    void setScrollY(int y);
    int scrollY() const { return m_scrollY; }

    // Fills rect black and lays the glow over it. origin: where the room box's top-left sits in the painter's coordinates; window: the
    // window's size, which sizes the box. glow: another page's lights than the current one.
    void paint(QPainter *p, const QRect &rect, const QPoint &origin, const QSize &window, const Glow *glow = nullptr) const;
    QLinearGradient gradient(const QRectF &box) const;  // A to B, corner to corner, like the icons'

signals:
    void changed();      // the pair changed: repaint what's lit. The pair is fixed today, so it doesn't fire.
    void glowChanged();  // the showing page's lights changed: repaint what paints the room
    void scrolled();     // the showing page scrolled

private:
    friend Room &room();
    Room();

    QColor m_a;
    QColor m_b;
    Glow m_glow;
    int m_scrollY = 0;
};

Room &room();

// Paints the room into widget w's rect. The glow is fixed to the window's top-left, shifted by shift: a scrolled list passes its offset
// so its glow moves with its rows, and Qt can still scroll it by moving pixels.
void paintRoom(QPainter *p, const QWidget *w, const QRect &rect, const QPoint &shift = {});

// The window's backdrop: the room, behind every page that doesn't paint its own.
class RoomBackdrop : public QWidget {
    Q_OBJECT
public:
    explicit RoomBackdrop(QWidget *parent = nullptr);

protected:
    void paintEvent(QPaintEvent *event) override;
};

// The two colours a picture lights the room with, from a small sample of it: the strongest hue and the strongest different one, both
// lifted so they glow on black. Grey pictures give nothing.
std::optional<std::pair<QColor, QColor>> pickPair(const QImage &sample);

// A channel's two colours: its logo's, when the logo is colourful, else a pair from its name. Stable per logo and name.
std::pair<QColor, QColor> channelPair(const QString &name, const QPixmap &logo = {});

// The design's stand-in for a channel's picture: two soft lights in its colours over a night sky, and a thin horizon. Clipped to a
// rounded rect of radius.
void paintPicture(QPainter *p, const QRectF &rect, const QColor &a, const QColor &b, double radius);

// A channel's mark on a px disc: its logo on a dark plate (a light one for a dark logo), or its initials on a disc tinted by its name.
// Cached.
QPixmap logoDisc(const QPixmap &logo, const QString &name, int px, qreal dpr);

// A category's icon in the design's set, from its name's kind: sports, news, kids, ... international.
QString categoryIcon(const QString &name);

// The app's mark (sign-in, the splash): a white px tile with rounded corners and a screen on it in the room's colours. Cached.
QPixmap appMark(int px, qreal dpr);

// A playlist's letter on a px disc: lit, white on the room's gradient; otherwise light grey on dark.
QPixmap avatar(const QString &name, int px, qreal dpr, bool lit);

// The states' mark: a white px disc with a glyph px icon in the room's colours. kind is the design's, or an older icon's name, which maps
// to the design's where one matches (kindOf).
QPixmap iconDisc(const QString &kind, int px, int glyph, qreal dpr);
QString kindOf(const QString &name);  // an older icon name's counterpart in the design's set, or name itself

// The design's busy ring: a faint track and a quarter arc in colour A, turned angle degrees clockwise.
void paintSpinner(QPainter *p, const QRectF &box, double stroke, int angle);

// The design's icon set, 24 px grid: kind at px logical pixels, filled with the room's gradient, or with solid when given. Cached.
bool hasIcon(const QString &kind);
QPixmap icon(const QString &kind, int px, qreal dpr, const std::optional<QColor> &solid = std::nullopt);
QIcon qicon(const QString &kind, int px, const std::optional<QColor> &solid = std::nullopt);  // for a menu or a line edit

// A white face with the room's colours inside: a round key (text empty) or a pill with an icon and a label. The widget keeps RING px
// around the face for the hover halo and the keyboard focus ring, so a layout spaces faces RING * 2 closer than the design's gap.
//
// Hover lays a soft halo around the face, press shrinks it to 94%, keyboard focus rings it white, disabled dims it to 40%. A checkable
// one can show the design's toggle dot, a gradient ring that fills when on.
class FaceButton : public QAbstractButton {
    Q_OBJECT
public:
    static constexpr int RING = 5;

    FaceButton(const QString &iconKind, int face, QWidget *parent = nullptr);
    FaceButton(const QString &iconKind, const QString &text, int face, QWidget *parent = nullptr);

    void setIconKind(const QString &kind);
    const QString &iconKind() const { return m_kind; }
    void setGlyph(int px);  // the icon's size; a round key's default is about half its face
    void setTextPx(int px);
    void setDanger(bool on);    // a destructive action: red label and icon
    void setToggleDot(bool on);  // a checkable pill's on/off dot in place of an icon
    void setFaceWidth(int px);   // a round key as a wider pill without a label (0: round)
    void setFace(int px, int glyph);  // a new size: the OSD's keys shrink in Picture-in-Picture
    void setIconTrailing(bool on);  // the icon after the label, as "See all" has it
    void setAfterIcon(const QString &kind, int px);  // a second, smaller icon after the label: a menu's chevron
    void setLiveDot(bool on);  // a small red dot in place of the icon, as the Guide's "Now" has it
    int face() const { return m_face; }

    QSize sizeHint() const override;
    QSize minimumSizeHint() const override;

protected:
    void paintEvent(QPaintEvent *event) override;
    void enterEvent(QEnterEvent *event) override;
    void leaveEvent(QEvent *event) override;

private:
    QRectF faceRect() const;

    QString m_kind;
    int m_face;
    int m_glyph;
    int m_textPx = 14;
    int m_faceWidth = 0;
    bool m_danger = false;
    bool m_dot = false;
    bool m_trailing = false;
    bool m_liveDot = false;
    QString m_after;
    int m_afterPx = 14;
};

// A FaceButton's look on a QPushButton, for dialogs and forms: a white pill, an optional icon (the button's own QIcon, a spinner say,
// before the kind), the label in ink (red for a destructive one). It keeps QPushButton's default-button behaviour. The one holding focus wears the white ring, the design's mark for the
// key Enter presses. RING px around the face hold the ring and the hover halo.
class FacePushButton : public QPushButton {
    Q_OBJECT
public:
    static constexpr int RING = FaceButton::RING;

    explicit FacePushButton(const QString &text, QWidget *parent = nullptr);
    void setIconKind(const QString &kind);  // empty: none
    void setDanger(bool on);
    void setFace(int px);  // the face's height, 44 by default. Without a label it's a round key.
    void setLabelSize(int textPx, int glyph);  // 14 and 18 by default; the states' small keys use 13

    QSize sizeHint() const override;
    QSize minimumSizeHint() const override;

protected:
    void paintEvent(QPaintEvent *event) override;
    void enterEvent(QEnterEvent *event) override;
    void leaveEvent(QEvent *event) override;

private:
    QString m_kind;
    bool m_danger = false;
    int m_face = 44;
    int m_textPx = 14;
    int m_glyph = 18;
};

// The design's toggle switch (Settings): a 56 x 32 track, the room's gradient when on, a white knob.
void paintSwitch(QPainter *p, const QRectF &track, bool on, double knob = -1);

// The playing indicator: four bars bouncing out of phase, A, white, A, A. phase in seconds.
void paintEqualizer(QPainter *p, const QRectF &box, double phase, const QColor &a);

}  // namespace ambient
