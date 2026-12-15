#pragma once
// The video area, the mpv GL widget plus composited overlay widgets.
//
// Overlays are children of this container, siblings drawn on top of the QOpenGLWidget by Qt's compositor:
//
// - OsdBar: the bottom control strip (previous and next channel, pause, mute and volume, behind-live readout, Low Latency toggle,
//   Picture-in-Picture, fullscreen). It auto-hides on mouse inactivity, and sheds secondary controls in tiers as its width shrinks.
// - NowPlayingCard: the top-left channel and programme card.
// - ChannelLabel: a transient channel-name banner, in PiP or narrow only: elsewhere the now-playing card already names it.
// - StatusPanel: a centered "Connecting..." glass panel with a spinner.
// - IdleState: a centered empty state while nothing is loaded.
// - ReconnectOverlay: a centered "Reconnecting..." or "Channel unavailable" panel with Retry.
// - Toast: a transient warning, a software-decode fallback say.
//
// A one-second timer, running only while something is loaded and the video is on screen, refreshes the resolution and the "~Ns behind"
// live readout. Picture-in-Picture is driven by the main window, which reparents and reflags the top window; this container handles the
// PiP-mode drag-to-move and the aspect-locked resize from any edge or corner.

#include "xtream/models.h"

#include <QFrame>
#include <QLabel>
#include <QPoint>
#include <QPushButton>
#include <QTimer>
#include <QWidget>

#include <functional>
#include <optional>
#include <utility>

class MpvGlWidget;
class PlayerController;
class QHBoxLayout;
class QProgressBar;
class QSlider;
class QSpacerItem;
class ChannelKey;
class VolumePill;

namespace ambient {
class FaceButton;
}

// A QLabel that elides its text with "..." to whatever width the layout gives it: a plain QLabel hard-clips mid-glyph. sizeHint still
// reports the full text, so layouts offer it room when there is some; minimumSizeHint is about 0, so it yields first when there isn't.
// The full text is the tooltip whenever elided.
class ElidedLabel : public QLabel {
    Q_OBJECT
public:
    explicit ElidedLabel(const QString &text = {}, QWidget *parent = nullptr);
    void setText(const QString &text);
    const QString &fullText() const { return m_full; }
    QSize minimumSizeHint() const override;

protected:
    void resizeEvent(QResizeEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    void syncTooltip();

    QString m_full;
};

// Runs deferred overlay repaints between video frames, never inside one.
//
// The video is a render-to-texture QOpenGLWidget. When a raster update over it lands in the same window repaint as a video frame, Qt
// repaints the video widget's whole area in raster: every overlay on it, not just the few dirty pixels. Measured on the GPU with a 4K
// stream and the OSD up: folding the LIVE dot's pulse into the frames' repaints cost a full-area repaint on every tick and saved no
// compositions; issued between frames, the same repaints touch only their own pixels.
//
// So callSoon(fn) runs fn, something that calls update(), on the next frameSwapped, emitted after every window composition, unless a
// video frame is already on its way: the repaint would join that frame's window repaint, so it waits for the next swap instead. With no
// swaps at all, a paused or stalled video with nothing else repainting, fn runs after the longest wait, which also bounds the wait.
class FrameSync : public QObject {
    Q_OBJECT
public:
    FrameSync(QWidget *owner, MpvGlWidget *video);
    void callSoon(std::function<void()> fn);

private:
    void onSwapped();
    void run();

    MpvGlWidget *m_video;
    QList<std::function<void()>> m_pending;
    QTimer m_timer;
};

// A small indeterminate spinner: a rotating accent arc over a faint track. Animates only while visible.
class OverlaySpinner : public QWidget {
    Q_OBJECT
public:
    explicit OverlaySpinner(int size = 20, QWidget *parent = nullptr);

protected:
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    int m_angle = 0;
    QTimer m_timer;
};

// A thin line showing buffer health along the top of the OSD bar: the room's gradient as far as the demuxer cache reaches its readahead
// target. Live TV has no seekable timeline, so this stands in for one.
class BufferBar : public QWidget {
    Q_OBJECT
public:
    explicit BufferBar(QWidget *parent = nullptr);
    void setFraction(double fraction);

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    double m_fraction = 0.0;
};

// The bottom control strip, the design's fullscreen bar: black glass with the buffer line along its top, the channels Up and Down zap to,
// play, the volume pill, how far behind live, low latency, then Picture-in-Picture and fullscreen. Compact (PiP) is a small pill of four
// round keys: play, mute, Picture-in-Picture and fullscreen. Talks to the controller and reflects its state.
class OsdBar : public QWidget {
    Q_OBJECT
public:
    explicit OsdBar(PlayerController *controller, QWidget *parent = nullptr);

    void syncFromController();
    void setChannelName(const QString &name);
    // Leaves out the channel name while the now-playing card shows it, and the WxH readout while a quality badge shows the tier: every
    // text run over the video is overlay area to compose, and saying it twice is noise.
    void setShownElsewhere(bool title, bool res);
    void updateLiveStats(const std::optional<std::pair<qint64, qint64>> &size, std::optional<double> behind);
    void setBuffer(double fraction);
    void setTiny(bool tiny);  // PiP at its smallest: the keys shrink to the design's 28 and 26
    void setCompact(bool compact);  // the most compact tier, for PiP: only play/pause, mute, PiP and fullscreen stay
    bool isCompact() const { return m_compact; }
    // The channels Up and Down zap to, named on the keys left of play. An empty name disables its key.
    void setNeighbours(const QString &prevNumber, const QString &prevName, const QString &nextNumber, const QString &nextName);
    void setFullscreenShown(bool on);  // the fullscreen key enters or leaves
    // Beside another screen each needs its own volume: the pill stays longest, and Picture-in-Picture, which floats one screen, goes.
    void setSharing(bool on);
    void refreshLowLat(bool on);
    void refreshPause(bool paused);
    void refreshMute(bool muted);

    ambient::FaceButton *btnPause = nullptr;
    ChannelKey *btnSkipBack = nullptr;
    ChannelKey *btnSkipForward = nullptr;
    ambient::FaceButton *btnMute = nullptr;  // in PiP, or when the volume pill doesn't fit
    VolumePill *volume = nullptr;
    ElidedLabel *lblChannel = nullptr;
    QLabel *lblRes = nullptr;
    QLabel *lblDelay = nullptr;
    ambient::FaceButton *btnLowLat = nullptr;
    ambient::FaceButton *btnPip = nullptr;
    ambient::FaceButton *btnFull = nullptr;
    BufferBar *bufferBar = nullptr;

signals:
    void fullscreenRequested();
    void pipRequested();
    void skipBackRequested();
    void skipForwardRequested();
    void playerChanged();  // the user changed volume, mute or low latency here: worth saving

protected:
    void resizeEvent(QResizeEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    void setResolution(const std::optional<std::pair<qint64, qint64>> &size);
    void applyMode();
    void refit();
    void toggleMute();

    PlayerController *m_controller;
    QString m_channelName;
    QString m_resText;
    bool m_titleElsewhere = false;
    bool m_resElsewhere = false;
    bool m_compact = false;
    bool m_tiny = false;
    bool m_sharing = false;
    bool m_delayHasData = false;
    QWidget *m_keys = nullptr;  // the two channel keys, stacked
    QHBoxLayout *m_row = nullptr;
    QHBoxLayout *m_ends = nullptr;  // Picture-in-Picture and fullscreen
};

// A transient top channel-name banner, shown on a zap only where the now-playing card can't show.
// The design's channel chip, top left: the logo on a small disc, the name, the number, on black glass. It flashes on a zap where the
// now-playing card can't show, and stays with the controls in Picture-in-Picture.
class ChannelLabel : public QLabel {
    Q_OBJECT
public:
    explicit ChannelLabel(QWidget *parent = nullptr);
    void setChannel(const QString &name, std::optional<qint64> number);
    void setLogo(const QPixmap &logo);
    void flash(const QString &text, int msec = 3000);
    void fit();  // sizes to the name, within the parent
    void setInset(int px);
    void reposition();
    bool hasChannel() const { return !m_name.isEmpty(); }

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    QString m_name;
    QString m_number;
    QPixmap m_logo;
    int m_inset = 12;
    QTimer m_timer;
};

// A centered glass panel with an optional spinner: "Connecting to...", "Loading channels...".
class StatusPanel : public QFrame {
    Q_OBJECT
public:
    explicit StatusPanel(QWidget *parent = nullptr);
    void setStatus(const QString &text, bool busy);
    void fit();

private:
    OverlaySpinner *m_spinner;
    ElidedLabel *m_label;
};

// The empty state while nothing is loaded: a soft accent glow, an icon disc, a headline and a dim hint, centered on the black video.
class IdleState : public QWidget {
    Q_OBJECT
public:
    explicit IdleState(QWidget *parent = nullptr);
    void setText(const QString &title, const QString &hint);
    QString title() const;
    QString hint() const;

protected:
    void resizeEvent(QResizeEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    void fitText();

    QLabel *m_icon;
    QLabel *m_title;
    QLabel *m_hint;
    QWidget *m_textCol;
};

// A centered panel for reconnect progress and final failure, with Retry.
class ReconnectOverlay : public QWidget {
    Q_OBJECT
public:
    enum class Mode { Hidden, Reconnecting, Failed };

    explicit ReconnectOverlay(PlayerController *controller, QWidget *parent = nullptr);

    Mode mode() const { return m_mode; }
    void showReconnecting(int attempt);
    // The failure panel. onAction replaces the default Retry ("Switch to <backup feed>"), and actionIcon is its icon.
    void showFailed(const QString &title = QStringLiteral("Channel unavailable"), const std::optional<QString> &detail = std::nullopt, const QString &action = QStringLiteral("Retry"),
                    std::function<void()> onAction = nullptr, const QString &actionIcon = QStringLiteral("refresh"));
    void hideOverlay();
    void reposition();

    QLabel *label = nullptr;
    QLabel *detail = nullptr;
    QPushButton *retry = nullptr;      // the panel's action: Retry, or "Watch <backup>" when another copy is listed
    QPushButton *retryAlso = nullptr;  // Retry beside a backup offer

private:
    void set(Mode mode, const QString &title, const QString &detailText, const QString &action, const QString &icon = {});
    void onRetry();
    void showPanel();
    void fit();

    PlayerController *m_controller;
    Mode m_mode = Mode::Hidden;
    OverlaySpinner *m_spinner;
    QLabel *m_icon;
    std::function<void()> m_onAction;
    QString m_actionIcon = QStringLiteral("refresh");
    QSpacerItem *m_btnGap;
    QSpacerItem *m_titleGap;
};

// A transient warning that auto-hides, floated just above the OSD bar.
// The design's notice pill: black glass, a white disc with an icon (a check for done, a warning by default), the text.
class Toast : public QLabel {
    Q_OBJECT
public:
    explicit Toast(QWidget *parent = nullptr);
    // icon: the design's kind in the white disc, or "spinner" for a busy ring in its place.
    void flash(const QString &text, int msec = 6000, const QString &icon = QStringLiteral("warning"));
    void setBottomOffset(int px);
    void reposition();
    // The window's notice over a page rather than the video: a dark solid pill, smaller, 13 px.
    void setWindowStyle(bool on);

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    void applyMargins();

    QString m_icon;
    bool m_window = false;
    int m_angle = 0;
    QTimer m_spin;
    int m_bottom = 96;  // distance from the parent's bottom edge
    QTimer m_timer;
};

class VideoContainer;

// One invisible edge or corner grip that resizes the PiP window, aspect-locked. Eight of these ring the window border, above the video
// and OSD, so they catch the border drag whatever's underneath. Only the bottom-right one paints a small visible grip.
class ResizeHandle : public QWidget {
    Q_OBJECT
public:
    ResizeHandle(VideoContainer *container, const QString &direction);
    const QString &direction() const { return m_dir; }

protected:
    void paintEvent(QPaintEvent *event) override;
    bool event(QEvent *event) override;
    void mousePressEvent(QMouseEvent *event) override;
    void mouseMoveEvent(QMouseEvent *event) override;
    void mouseReleaseEvent(QMouseEvent *event) override;

private:
    QRect compute(int dx, int dy) const;

    VideoContainer *m_container;
    QString m_dir;
    QPoint m_startGlobal;
    std::optional<QRect> m_startRect;
};

// The top-right video overlay, left of the gear: a resolution tier badge (4K gold, FHD and HD green), HDR and frame-rate badges, and a
// wall clock. Mouse-transparent, and it follows the gear button's visibility.
class VideoBadges : public QWidget {
    Q_OBJECT
public:
    explicit VideoBadges(QWidget *parent = nullptr);
    void setVideo(const std::optional<std::pair<qint64, qint64>> &size, std::optional<double> fps, bool hdr);
    bool hasKey() const { return m_hasKey; }
    QLabel *resBadge() const { return m_res; }
    QLabel *fpsBadge() const { return m_fps; }

protected:
    void paintEvent(QPaintEvent *event) override;
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;

private:
    QLabel *badge(const QString &text = {});
    void updateClock();

    QLabel *m_res;
    QLabel *m_hdr;
    QLabel *m_fps;
    QLabel *m_clock;
    bool m_hasKey = false;
    QString m_key;
    QTimer m_tick;
};

// The top-left video overlay: channel logo or initials, name, LIVE pill, the current programme, and a start-progress-end time row.
// Shows and hides with the OSD. The data comes from the main window; no network here.
class NowPlayingCard : public QWidget {
    Q_OBJECT
public:
    static constexpr int MAX_WIDTH = 460;
    static constexpr int MIN_WIDTH = 240;  // below this the owner hides the card instead

    explicit NowPlayingCard(QWidget *parent = nullptr, FrameSync *frameSync = nullptr);

    void setCardMaxWidth(int width);  // caps the card to the room the video column actually has
    void setChannel(const QString &name, const QPixmap &logo = {}, std::optional<qint64> number = std::nullopt);
    void clear();  // forget the channel, nothing's loaded any more, and hide
    void setLogo(const QPixmap &logo);
    void setProgram(const QString &program, const QString &start, const QString &end, double fraction);
    void clearProgram();
    bool hasChannel() const { return m_hasChannel; }

protected:
    void paintEvent(QPaintEvent *event) override;

private:
    void fitContent();

    bool m_hasChannel = false;
    QString m_rawName;  // for the logo disc's initials
    QLabel *m_logo;
    ElidedLabel *m_name;
    QFrame *m_live;
    ElidedLabel *m_program;
    QLabel *m_start;
    QLabel *m_end;
    QWidget *m_progress;
    QWidget *m_timeBox;
};

// Hosts the mpv GL widget and all overlays, and manages the OSD's auto-hide and PiP.
class VideoContainer : public QWidget {
    Q_OBJECT
public:
    VideoContainer(MpvGlWidget *video, PlayerController *controller, QWidget *parent = nullptr);

    void refreshTheme();
    void setFullscreen(bool on);
    void showStatus(const QString &text, bool busy = true);
    void clearStatus();
    void setIdle(bool idle, const std::optional<QString> &title = std::nullopt, const std::optional<QString> &hint = std::nullopt);
    bool isIdle() const { return m_idle; }
    void setPip(bool on);
    void setSharing(bool on);  // multi-screen: another screen is beside this one
    double pipAspect() const;
    void showOsd();
    // The split view puts the player's controls under the video (WatchInfo): no OSD, card, gear or badges over the picture then.
    // Fullscreen and PiP turn it off and the overlays come back.
    void setControlsBelow(bool on);
    bool hasStatus() const { return m_statusText.has_value(); }
    // Tests: the design's stand-in picture in a and b where the video would be, since a hidden window has no video to show; black when a
    // is invalid.
    void setStandInForTests(const QColor &a, const QColor &b);

    MpvGlWidget *video;
    IdleState *idleState;
    OsdBar *osd;
    ChannelLabel *channelLabel;
    StatusPanel *statusPanel;
    ReconnectOverlay *reconnect;
    Toast *toast;
    NowPlayingCard *nowPlaying;
    QPushButton *gearBtn;
    VideoBadges *badges;

signals:
    void fullscreenRequested();
    void pipRequested();
    void skipBackRequested();
    void skipForwardRequested();

protected:
    void resizeEvent(QResizeEvent *event) override;
    void showEvent(QShowEvent *event) override;
    void hideEvent(QHideEvent *event) override;
    bool eventFilter(QObject *watched, QEvent *event) override;
    void mouseMoveEvent(QMouseEvent *event) override;
    void mouseDoubleClickEvent(QMouseEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    std::optional<std::pair<QColor, QColor>> m_standIn;
    QWidget *m_dim;  // the design's 60% shade over the picture under a status or reconnect panel
    int edge() const;
    bool crowded() const { return m_sharing && width() < 360; }  // beside another screen in a small window: PiP's small keys
    void placeOsd();
    void placeGear();
    int cardRoom() const;
    bool cardFits() const;
    void restack();
    void layoutResizeHandles();
    void syncStatsTimer();
    void syncBadges();
    void syncIdleVisibility();
    bool startNativeMove();
    void syncDim();
    void revealOverlays();
    void maybeHideOsd();
    void onChannelChanged(const Stream &stream);
    void onPlaybackStarted();
    void onReconnecting(int attempt);
    void onRecovered();
    void onWatchdogFailed();
    void onStopped();
    void updateLiveStats();

    PlayerController *m_controller;
    FrameSync *m_frameSync;
    QList<ResizeHandle *> m_resizeHandles;
    QTimer m_hideTimer;
    bool m_fullscreen = false;
    bool m_pip = false;
    bool m_idle = false;
    bool m_controlsBelow = false;
    bool m_sharing = false;
    std::optional<QString> m_statusText;
    std::optional<QPoint> m_dragOffset;
    QTimer m_dragKeepalive;
    QTimer m_statsTimer;
};
