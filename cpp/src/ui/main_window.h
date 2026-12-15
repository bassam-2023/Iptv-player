#pragma once
// The category and channel browser, the embedded video, the OSD and hotkeys.
//
// The window owns the mpv GL widget, the PlayerController and the VideoContainer. It handles channel selection, hotkeys, fullscreen and
// the persistence of the last-watched channel and the player's preferences.

#include "config.h"
#include "startup.h"
#include "ui/live_browser.h"
#include "xtream/client.h"
#include "xtream/models.h"

#include <QJsonArray>
#include <QJsonObject>
#include <QMainWindow>
#include <QPixmap>
#include <QPushButton>
#include <QSet>
#include <QTimer>

#include <functional>
#include <list>
#include <memory>
#include <optional>
#include <utility>

class ChannelDelegate;
class EmptyState;
class ListSkeleton;
class Toast;
class HomePage;
class MenuHeader;
class MultiScreen;
class MpvGlWidget;
class PlayerController;
class QAction;
class QFrame;
class QBoxLayout;
class QLabel;
class QLineEdit;
class QListWidget;
class QListWidgetItem;
class QMenu;
class QStackedWidget;
class TitleBar;
class UpdateDialog;
class VideoContainer;
class WatchColumn;
class WatchInfo;
struct EpgLine;
struct TrackInfo;

// #BrowserTitle: a QPushButton whose label is elided to its real content width, since QPushButton never elides, so a long provider category
// name was sliced mid-glyph at the column edge. setFullText keeps the whole name, also the tooltip while it's elided.
class ElidingButton : public QPushButton {
    Q_OBJECT
public:
    explicit ElidingButton(QWidget *parent = nullptr);
    const QString &fullText() const { return m_full; }
    void setFullText(const QString &text);

protected:
    void resizeEvent(QResizeEvent *event) override;
    void changeEvent(QEvent *event) override;

private:
    void fit();

    QString m_full;
};

class MainWindow : public QMainWindow, public startup::Window {
    Q_OBJECT
public:
    MainWindow(config::Config *config, std::shared_ptr<xtream::XtreamClient> client);
    ~MainWindow() override;

    void setAccountInfo(const std::optional<QJsonObject> &userInfo);  // the startup sign-in answered after the window was built, or didn't
    void showForStart();      // the first show, hidden in a test run
    void startAfterSignIn();  // the sign-in has answered: what waits on it after the first show may run
    void showEarly() override;
    void hideForDialog() override;
    void closeUnshown() override;
    void adoptFixedProfile(const QList<config::Profile> &profiles, const config::Profile &profile, std::shared_ptr<xtream::XtreamClient> client,
                           const std::optional<QJsonObject> &userInfo) override;

    // For the benches and checks that drive the real window.
    QListWidget *channelList() const;
    QListWidget *categoryModel() const { return m_listCat; }
    CategoryGrid *categoryGrid() const { return m_catGrid; }
    // The screenshot bench: shows row as if it were playing, its panel and lit row, without starting the player.
    void previewWatchingForTests(int row);
    void previewFullscreenForTests(int row);  // the fullscreen overlays over that row, without taking the screen
    // Tests: the video's states ("opening", "reconnecting", "failed", "idle"; empty clears them) and the page's ("loading", "error",
    // "nomatch", "empty", "banner", "notice"; empty clears them), for a hidden run to photograph.
    void previewVideoStateForTests(const QString &state);
    void previewPipForTests(const QSize &size);  // after previewFullscreenForTests: Picture-in-Picture at that size
    void previewPageStateForTests(const QString &state);
    PlayerController *controller() const { return m_controller; }
    VideoContainer *videoContainer() const { return m_videoContainer; }
    MpvGlWidget *videoWidget() const { return m_videoWidget; }
    // Multi-screen: a second player beside the first. The second is made the first time it's opened.
    MultiScreen *multiScreen() const { return m_screens; }
    PlayerController *secondController() const { return m_controller2; }
    VideoContainer *secondContainer() const { return m_container2; }
    void setMultiScreen(bool on);
    void playSecond(const Stream &stream);
    HomePage *homePage() const { return m_home; }
    WatchInfo *watchInfo() const { return m_watchInfo; }
    QLineEdit *filterEdit() const { return m_edFilter; }
    QStackedWidget *liveStack() const { return m_liveStack; }
    const QList<Stream> &channels() const { return m_channels; }
    const QList<Stream> &favorites() const { return m_favorites; }
    const QList<Stream> &recent() const { return m_recent; }
    bool isFullscreenMode() const { return m_isFullscreen; }
    bool isPipMode() const { return m_isPip; }
    void playStream(const Stream &stream);
    void openCategory(const CategoryId &id);
    void showCategories();
    void showPlayer();
    void toggleFavorite(const Stream &stream);
    void zap(int delta);
    void setStreamFormat(const QString &format);
    void switchProfile(const config::Profile &profile, std::function<void()> onApplied = {});
    void setFullscreenMode(bool on);
    void setPipMode(bool on);
    void showHome();
    void loadSearchIndex();
    bool hasSearchIndex() const { return m_searchIndex.has_value(); }
    void onHomeNav();

protected:
    void showEvent(QShowEvent *event) override;
    void changeEvent(QEvent *event) override;
    void resizeEvent(QResizeEvent *event) override;
    void keyPressEvent(QKeyEvent *event) override;
    void closeEvent(QCloseEvent *event) override;
    bool nativeEvent(const QByteArray &eventType, void *message, qintptr *result) override;

private:
    struct EpgEntry;
    struct CardWaiter;
    struct CatalogEntry;

    // Construction
    void buildUi();
    QFrame *buildNetBanner();
    void wireHome();
    void wireController();

    // The net banner
    void showNetBanner(const QString &message);
    void hideNetBanner();
    void retryAfterNetError();
    void onNetError(const std::exception_ptr &error);

    // Home
    void refreshHome();
    void updateAccountCard();
    void warnIfExpiringSoon();  // once a start: three weeks or less left on the subscription
    std::pair<QString, QList<Stream>> homeSample(const QSet<qint64> &onHome) const;
    QList<std::pair<Stream, QString>> recentRows() const;
    void onSettingsLowLatency(bool on);
    void toggleFeaturedFavorite();
    void syncLiveChrome();
    void fitLiveSplit();
    void onHomeProfileChosen(const config::Profile &profile);
    void onHomeContinue();
    void onHomeChannelChosen(const Stream &stream);
    void onSearchCategory(const Category &category);
    void pushHomeStats();
    void loadGuide();
    void fetchGuideEpg(qint64 streamId);
    void onLiveTvNav();
    void fetchHeroEpg(const Stream &stream);
    void onHeroEpg(qint64 id, const QJsonArray &listings);

    // History and saving
    void loadRecent(const QString &profileName);
    QList<Stream> loadFavoriteStreams(const QString &profileName) const;
    void recordRecent(const Stream &stream);
    void flushRecent();
    void queueConfigSave();
    void flushConfig();
    void warnSaveFailed();
    QJsonArray recentDicts() const;

    // Logos
    void loadCardLogo(const QString &url, std::function<void(const QPixmap &)> callback, int priority = 0);
    void cacheCardLogo(const QString &url, const QPixmap &pixmap);
    QPixmap rowLogo(int row);
    QPixmap cachedRowLogo(const QString &url);
    void loadRowLogo(const QString &url);
    void onRowLogo(const QString &url, int epoch, const QImage &image);

    // The channel index and catalogue cache
    void onSearchIndex(const QList<Stream> &streams);
    void cachedFetch(const QString &key, std::function<QList<Stream>()> fetch, std::function<void(const QList<Stream> &)> onResult, std::function<void(const std::exception_ptr &)> onError, double ttl);
    static QString errorText(const std::exception_ptr &error);

    // Now playing
    void fetchNowPlaying(const Stream &stream);
    void onNowPlayingEpg(qint64 id, const QJsonArray &listings);
    void onPlayingChanged(const Stream &stream);
    void syncWatchInfo(const Stream &stream);
    void syncNeighbours();  // the channel keys under the video: the rows Up and Down would zap to
    void watchToggleFavorite();

    // Categories
    void syncCatButtonText(QListWidgetItem *current);
    void loadCategories();
    void onCategories(const QList<Category> &categories);
    void onCategoryChanged(QListWidgetItem *current);
    void selectCategory(const CategoryId &id);
    void searchAllChannels(const QString &text);
    void syncRailPins();
    CategoryId currentCategoryId() const;

    // Channels
    void loadStreams(const CategoryId &id);
    void onStreams(const QList<Stream> &streams, int generation);
    void onStreamsError(const std::exception_ptr &error, int generation);
    void showFavorites();
    void showRecent();
    void populateChannels();
    std::optional<int> rowForStreamId(qint64 id) const;
    bool channelUnderway() const;
    const Stream *streamAtRow(int row) const;
    std::optional<qint64> playingLiveId() const;
    void resetChannelList();
    void showChannelsLoading();
    void setChannelState(const QString &state);
    void onChannelStateAction();
    void updateChannelCount();
    void onChannelClicked(QListWidgetItem *item);
    void onChannelMenu(const QPoint &pos);
    bool onChannelListMouse(QEvent *event);
    void startChannelDrag(int row);
    void ensureSecondScreen();
    void zapSecond(int delta);
    void syncSecondNeighbours();
    void fetchSecondNowPlaying(const Stream &stream);
    bool secondRefused() const;
    void onSecondFailed();
    void onStreamDropped(qint64 id, int screen);
    void swapScreens();
    void syncMultiAction();
    void syncSecondGearMenu();
    std::optional<qint64> secondLiveId() const;
    PlayerController *activeController() const;  // the selected screen's player
    VideoContainer *activeContainer() const;
    QString favLabel() const;
    void updateFavCategoryLabel();
    void applyChannelFilter();
    QList<int> shownRows() const;
    std::optional<int> stepRow(std::optional<int> row, int delta, bool wrap) const;
    bool onFilterKey(QKeyEvent *event);

    // EPG on the rows
    QList<int> visibleRows(int margin) const;
    void scheduleVisibleRefresh();
    void loadVisibleEpg();
    void pumpEpg();
    void onRowEpg(qint64 id, int epoch, const QJsonArray &listings);

    // Profiles
    QString profileName() const;
    void updateTitle();
    void onSwitchError(const config::Profile &profile, const std::exception_ptr &error);
    void closeClientLater(const std::shared_ptr<xtream::XtreamClient> &client);
    void invalidateProviderState();
    void applyProfile(const config::Profile &profile, std::shared_ptr<xtream::XtreamClient> client, const std::optional<QJsonObject> &userInfo, bool resumeLast = false);
    void addProfile();
    void editProfile(const config::Profile &profile);
    void deleteProfile(const config::Profile &profile);
    void removeCurrentProfile();

    // Notices and controller
    void setStatus(const QString &message);
    // icon: the notice's mark, the design's kind ("check", "warning"), or "spinner" for work under way.
    void notify(const QString &text, int msec = 3500, const QString &icon = QStringLiteral("check"));
    void placeNotice();
    void onControllerState(const QString &message);
    void onStreamUnhealthy(const Stream &stream);
    QList<Stream> backupFeeds(const Stream &stream) const;
    void offerBackupFeed(const Stream &stream);
    void switchToBackup(const Stream &backup);
    void checkForUpdates(bool silent);
    void onHwdecOk(const QString &name);
    void onHwdecWarning(const QString &message);

    // Frameless chrome
    bool osMaximized() const;
    void toggleMaximize();
    QRect clampedToScreen(const QRect &rect) const;
    void enterMaximized();
    void onTitlebarDrag();
    void nativeMove();
    bool snappable() const { return !m_isFullscreen && !m_isPip; }
    void syncSnap();
    void layoutEdgeGrips();
    void syncEdgeGrips();
    void onScrolling(bool scrolling);

    // Dialogs
    void showAccount();
    void showHotkeys();

    // The gear menu
    void syncGearMenu();
    void gearToggleFavorite();
    void fillTrackMenu(QMenu *menu, const QList<TrackInfo> &tracks, const QString &offLabel, bool audio);

    // Startup follow-ups
    void playPending();
    void afterShow();

    config::Config *m_config;
    std::shared_ptr<xtream::XtreamClient> m_client;
    std::optional<QJsonObject> m_userInfo;
    QString m_streamFormat;
    QSet<qint64> m_hlsFallbackIds;  // channels force-switched to HLS after looping or failing on .ts, per session and profile
    QSet<qint64> m_stuckFeedIds;    // channels whose feed got stuck after the HLS fallback this session: never offered as a backup copy

    QList<Category> m_categories;
    QList<Stream> m_channels;
    int m_channelGeneration = 0;
    bool m_isFullscreen = false;
    bool m_netErrorActive = false;
    std::optional<qint64> m_watchSid;
    std::optional<qint64> m_previewId;  // previewWatchingForTests: the row shown as playing
    std::shared_ptr<xtream::HttpSession> m_iconSession;
    // Bumped on every profile switch and credential edit: every provider answer captures it and is dropped if it changed.
    int m_profileGen = 0;
    int m_switchSeq = 0;  // only the newest requested profile switch applies
    std::list<std::pair<QString, CatalogEntry>> *m_catalogCache;

    // The channel list. Row index is the index into m_channels; m_rowById is its reverse map, m_chanKeys the casefolded names the filter
    // matches, m_filterRows the rows the filter currently shows (nothing means all).
    QHash<qint64, int> m_rowById;
    QStringList m_chanKeys;
    std::optional<QList<int>> m_filterRows;
    int m_chanStateGen = -1;
    QHash<qint64, EpgEntry> *m_epgCache;
    QSet<qint64> m_epgFetching;
    QList<qint64> m_epgQueue;
    int m_epgEpoch = 0;
    std::list<std::pair<QString, QPixmap>> m_iconList;
    QHash<QString, std::list<std::pair<QString, QPixmap>>::iterator> m_iconIndex;
    QHash<QString, double> m_iconFetching;
    QSet<QString> m_iconFailed;
    qint64 m_lastClickId = 0;
    double m_lastClickAt = 0.0;

    QList<config::Profile> m_profiles;
    std::optional<config::Profile> m_activeProfile;
    QList<Stream> m_favorites;
    QSet<qint64> m_favIds;
    QList<Stream> m_recent;
    QHash<qint64, qint64> m_recentWhen;
    QTimer m_recentSaveTimer;
    std::optional<QString> m_recentProfile;
    QTimer m_configSaveTimer;
    bool m_saveWarned = false;
    bool m_closing = false;
    std::optional<QList<Stream>> m_searchIndex;
    std::optional<int> m_searchIndexGen;
    bool m_guideWaiting = false;
    QString m_decoderText = QStringLiteral("—");
    bool m_decoderHw = false;
    std::optional<Stream> m_featuredStream;
    std::list<std::pair<QString, QPixmap>> m_homeLogoList;
    QHash<QString, std::list<std::pair<QString, QPixmap>>::iterator> m_homeLogoIndex;
    qint64 m_homeLogoBytes = 0;
    QHash<QString, std::shared_ptr<CardWaiter>> m_cardLogoWaiters;

    CategoryId m_pendingRestoreCat;
    std::optional<qint64> m_pendingRestoreStream;

    bool m_isWinMaximized = false;
    std::optional<QRect> m_preMaximizeGeometry;
    bool m_preFsOsMax = false;
    bool m_isPip = false;
    std::optional<QRect> m_prePipGeometry;
    bool m_prePipMaximized = false;

    MpvGlWidget *m_videoWidget = nullptr;
    PlayerController *m_controller = nullptr;
    VideoContainer *m_videoContainer = nullptr;
    MultiScreen *m_screens = nullptr;
    // The second screen: its own player, with its own volume and mute that start as the first's and are never saved.
    config::PlayerPrefs m_prefs2;
    MpvGlWidget *m_video2 = nullptr;
    PlayerController *m_controller2 = nullptr;
    VideoContainer *m_container2 = nullptr;
    std::optional<Stream> m_pending2;  // waits for the second screen's render context
    qint64 m_secondNowTarget = 0;
    QMenu *m_gearMenu2 = nullptr;
    MenuHeader *m_gearHeader2 = nullptr;
    QAction *m_actSwap = nullptr;
    QAction *m_actReload2 = nullptr;
    QAction *m_actMulti = nullptr;
    std::optional<QPoint> m_dragStart;  // a press on a channel row that may become a drag to a screen
    int m_dragRow = -1;
    UpdateDialog *m_updateDialog = nullptr;
    bool m_shown = false;
    bool m_holdStart = false;     // shown before the sign-in answered: afterShow waits for startAfterSignIn
    bool m_expiryChecked = false;  // warnIfExpiringSoon has looked at this start's account
    bool m_perfHideDone = false;  // perf_trace::hide applied once, before the first show
    std::optional<Stream> m_playAfterShow;
    bool m_listFromTop = false;  // a newly picked category's list starts at its top (see populateChannels)

    QListWidget *m_listCat = nullptr;
    QLineEdit *m_edFilter = nullptr;
    QTimer m_filterTimer;
    QListWidget *m_listChan = nullptr;
    ChannelDelegate *m_chanDelegate = nullptr;
    QTimer m_visibleTimer;
    QTimer m_epgTick;
    QWidget *m_chanState = nullptr;
    EmptyState *m_chanEmpty = nullptr;
    ListSkeleton *m_chanSkeleton = nullptr;
    QString m_chanStateAction;
    QStackedWidget *m_chanStack = nullptr;
    QTimer m_chanLoadingTimer;
    QPushButton *m_backBtn = nullptr;
    ElidingButton *m_catBtn = nullptr;
    QLabel *m_chanCount = nullptr;
    QWidget *m_leftPanel = nullptr;
    WatchInfo *m_watchInfo = nullptr;
    WatchColumn *m_watchCol = nullptr;
    QBoxLayout *m_rootLayout = nullptr;
    QBoxLayout *m_paneHeader = nullptr;  // the channel pane's header: a column, or one line under two screens
    QWidget *m_multiClose = nullptr;     // leaves multi-screen, at that line's end
    CategoryGrid *m_catGrid = nullptr;
    QStackedWidget *m_liveStack = nullptr;
    QWidget *m_liveSplit = nullptr;
    MenuHeader *m_gearHeader = nullptr;
    QAction *m_actReload = nullptr;
    QAction *m_actGearFav = nullptr;
    QAction *m_actHls = nullptr;
    QMenu *m_gearMenu = nullptr;  // the player menu: the gear over the video, and the menu key under it
    QMenu *m_audioMenu = nullptr;
    QMenu *m_subMenu = nullptr;
    QAction *m_gearTrackSep = nullptr;
    HomePage *m_home = nullptr;
    TitleBar *m_titlebar = nullptr;
    QFrame *m_netBanner = nullptr;
    QLabel *m_netBannerText = nullptr;
    Toast *m_notice = nullptr;
    QHash<QString, QWidget *> m_edgeGrips;
    bool m_scrolling = false;

    // The hero's EPG, for the dashboard of Phase 7.
    std::optional<qint64> m_heroEpgTarget;
    std::optional<qint64> m_heroMemoId;
    int m_heroMemoGen = 0;
    double m_heroMemoAt = 0.0;
    QJsonArray m_heroMemo;
    std::optional<qint64> m_nowPlayingTarget;
};
