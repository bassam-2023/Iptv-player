#pragma once
// Ambient, the app's single dark theme (see DESIGN.md): a black room lit only by the picture (ambient.h).
//
// Everything visual is defined here: colour tokens, fonts, and the global and OSD stylesheets, which
// are built from the current tokens so setAccent can swap the accent family. Read tokens at paint or
// build time, and never capture one at start-up: setAccent changes them.
//
// QSS can't do everything: soft drop shadows use addShadow, a cached pre-blurred underlay widget and
// no QGraphicsEffect; the pulsing LIVE dot is LiveDot; the inset selection rail is drawActiveRail.

#include <QColor>
#include <QFont>
#include <QObject>
#include <QString>
#include <QStringList>
#include <QWidget>

#include <functional>
#include <optional>

class QApplication;
class QElapsedTimer;
class QPainter;
class QTimer;

namespace theme {

// Surfaces: black, the room, and the few raised things in it
extern const QString APP_BG;        // window and page background: the room, #000
extern const QString SURFACE;       // sidebar, inputs
extern const QString SURFACE_DEEP;  // darker than SURFACE: Live TV's channel column
extern const QString CARD;          // cards, channel tiles, menus
extern const QString RAISED;        // hover, raised surface
extern const QString PANEL;         // behind the login card

// The white faces every button wears, and the ink on them
extern const QString FACE;
extern const QString INK;
extern const QString INK_SOFT;  // numbers on a face

// Accent: these follow setAccent
extern QString ACCENT;
extern QString ACCENT_HI;
extern QString ACCENT_DEEP;
extern QString ACCENT_FILL;
extern QString ACCENT_LINE;
extern QString ACCENT_HOVER;
extern QString ACCENT_PRESS;
extern QString ACCENT_WASH;
extern QString GRAD_HERO;
extern QString GRAD_ACCENT;
extern QString GRAD_ACCENT_HOVER;
extern QString GRAD_ACCENT_PRESS;
extern QString ACCENT_KEY;

// Text ramp
extern const QString TEXT_HI;
extern const QString TEXT;
extern const QString TEXT_SOFT;
extern const QString TEXT_DIM;
extern const QString TEXT_FAINT;
extern const QString TEXT_DISABLED;  // disabled or purely decorative, never content

// Signal colours
extern const QString LIVE;
extern const QString LIVE_HI;
extern const QString LIVE_FILL;
extern const QString LIVE_LINE;
extern const QString OK;
extern const QString GOLD;

// Semantic colours. They may share a hue with a signal colour, but use these for these meanings.
extern const QString DANGER;
extern const QString DANGER_HI;
extern const QString DANGER_SOFT;
extern const QString DANGER_FILL;
extern const QString DANGER_LINE;
extern const QString RATING;
extern const QString ON_OK;
extern const QString ON_GOLD;
extern const QString WHITE;
extern const QString TOGGLE_OFF;

// Title bar
extern const QString TITLE_SEP;
extern const QString WIN_BTN;
extern const QString WIN_BTN_HI;

// Lines and tints
extern const QString BORDER;
extern const QString BORDER_STRONG;
extern const QString HAIRLINE;
extern const QString WHITE_HOVER;
extern const QString GLASS;
extern const QString GLASS_HOVER;

// The OSD
extern const QString DELAY_TINT;
extern const QString OSD_TEXT;

inline constexpr int PAGE_GUTTER = 56;
inline constexpr int PAGE_TOP = 24;
inline constexpr int PAGE_MEASURE = 960;

extern QString UI_FONT;    // set by applyTheme
extern QString MONO_FONT;  // set by applyTheme

extern QString STYLESHEET;
extern QString OSD_STYLE;

struct AccentPreset {
    const char *key;
    const char *label;
    const char *accent;
    const char *hi;
    const char *deep;
    const char *grad0;
    const char *grad1;
    const char *second;  // the pair's other colour: the room's B when nothing plays
};
const QList<AccentPreset> &accentPresets();
inline constexpr auto DEFAULT_ACCENT = "violet";

// Switches the accent family and rebuilds the stylesheets. Call before building widgets. An unknown key
// falls back to the default. Returns the key actually applied.
QString setAccent(const QString &key);

void applyTheme(QApplication *app);
QString assetsDir();  // fonts and images; IPTV_ASSETS_DIR for a test or a bench run from the build folder

QFont mono(int sizePx = 12, QFont::Weight weight = QFont::Medium);  // size in pixels, like the QSS
// The UI font at px pixels. width is Bricolage's wdth axis in percent (the design's display sizes are 75-80%), tnum its tabular figures;
// the optical size follows the pixel size, as a browser's font-optical-sizing does.
QFont font(double px, int weight = 400, double width = 100.0, bool tnum = false);
// A display heading: font() with the design's tracking (letter-spacing in em).
QFont display(double px, int weight, double width, double trackingEm);
QColor qcolor(const QString &token);                                // hex, or QSS "rgba(r,g,b,a)" with 0-255 alpha
QString rgba(const QString &hexColor, int alpha);
QString mix(const QString &color, const QString &base, double t);

// Soft drop shadow, which QSS can't do. radius should match the widget's QSS border-radius. Calling it
// again updates the parameters. Painted by a mouse-transparent sibling stacked under widget, drawing a
// pre-blurred cached pixmap. Unlike a QGraphicsDropShadowEffect it never re-renders widget's subtree when
// a child updates, so it's safe on overlays above the GL video. It draws in the parent, so a parent that
// clips clips the shadow.
void addShadow(QWidget *widget, int blur = 40, int y = 14, int alpha = 150, double radius = 14,
               const std::optional<QString> &color = std::nullopt);

void addGlow(QWidget *widget, const QString &color, int blur = 10, int alpha = 200);  // a symmetric halo

// Absolute letter-spacing, which Qt Style Sheets silently ignore.
QFont track(const QFont &font, double px);
void track(QWidget *widget, double px);

// A small filled circle that pulses opacity on a loop, the design's livepulse (1.6 s, 1 to .35 to 1).
// Cheap by construction: it paints its own alpha from a time phase and repaints only its own pixels at
// about 20 fps. No QGraphicsOpacityEffect. The timer runs only while visible.
//
// schedule, when given, defers each repaint: over the GL video, just after the next video frame, because a
// repaint landing inside a frame's repaint makes Qt repaint every overlay on the video.
class LiveDot : public QWidget {
public:
    using Schedule = std::function<void(std::function<void()>)>;
    explicit LiveDot(const QString &color = LIVE, int size = 6, QWidget *parent = nullptr, Schedule schedule = {});
    ~LiveDot() override;

    // The pixel checks compare two moments, so tests hold the dot still.
    static void freezeForTests(bool frozen);

protected:
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    int phaseAlpha() const;
    void tick();
    void repaintNow();

    QColor m_color;
    Schedule m_schedule;
    int m_alpha;
    QElapsedTimer *m_clock;
    QTimer *m_timer;
};

// A border-hugging accent glow for text inputs on focus. Lives as a child of the widget.
class FocusGlow : public QObject {
public:
    explicit FocusGlow(QWidget *widget, const std::optional<QString> &color = std::nullopt, int blur = 9, int alpha = 90);

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;

private:
    QWidget *m_widget;
    std::optional<QString> m_color;
    int m_blur;
    int m_alpha;
};

// The design's floating inset selection rail along rect's left edge. Call from a paint event, instead of a
// QSS border-left.
void drawActiveRail(QPainter *painter, const QRect &rect, const std::optional<QString> &color = std::nullopt, int width = 3, int inset = 8);

// True while widget has keyboard-visible focus, the stand-in for CSS :focus-visible, for widgets that paint
// their own ring. Style others with #Name[focusVisible="true"].
bool focusVisible(const QWidget *widget);

}  // namespace theme
