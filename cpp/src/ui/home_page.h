#pragma once
// The persistent sidebar and the page stack it switches. The stack holds the dashboard (the featured
// channel's hero, Continue watching, favourites, a sample of the Live TV list and the playlists), Live TV (the host's widget), Favorites,
// Search, Settings and the TV Guide. Pure UI: it emits signals the main window wires to its playback and profile handlers, so no stream
// loading or playback lives here.

#include "config.h"
#include "ui/ambient.h"
#include "xtream/models.h"

#include <QFrame>
#include <QHash>
#include <QPixmap>
#include <QPointer>
#include <QPushButton>
#include <QWidget>

#include <functional>
#include <optional>
#include <utility>

class EmptyState;
class EpgGuide;
class FoldCover;
class NavButton;
class NavPill;
class QButtonGroup;
class QFrame;
class QGraphicsOpacityEffect;
class QGridLayout;
class QHBoxLayout;
class QLabel;
class QLineEdit;
class QScrollArea;
class QStackedWidget;
class QTimer;
class QVBoxLayout;

namespace home {
class Clickable;
class HeaderToolsBox;
class SectionHeader;
class SpotlightHero;
class SearchRow;
class TileCard;
class ToggleSwitch;
class ResizeScroll;

// One search result: a channel, a category or a playlist.
struct SearchHit {
    QString kind;  // "channel", "category" or "playlist"
    Stream stream;
    Category category;
    config::Profile profile;
    QString name() const;
};
}  // namespace home

namespace motion {
class ClockAnimation;
}

class HomePage : public QWidget {
    Q_OBJECT
public:
    // Fetches url (cached) and hands the pixmap to the callback, on success only.
    using LogoLoader = std::function<void(const QString &url, std::function<void(const QPixmap &)> done)>;
    using LogoLookup = std::function<QPixmap(const QString &url)>;  // the cached pixmap, or a null one
    using LogoRequest = std::function<void(const QString &url)>;

    explicit HomePage(const QString &version, LogoLoader logoLoader = {}, QWidget *parent = nullptr);

    void setLivePage(QWidget *widget);  // installs the host's Live TV widget into the shell, replacing the placeholder
    // Switches to Live TV. The host calls this when it already knows to go live, so it doesn't emit liveTvRequested: the host's own
    // handler calling back into this would recurse.
    void showLive();
    void setChromeVisible(bool visible);  // hides the header's links: fullscreen and PiP go edge to edge
    QWidget *navBar() const { return m_sidebar; }  // the page links, for the window's header
    QWidget *headerTools() const;                  // Home's search field and playlist chip, for the window's header
    void setLiveGlow(const ambient::Glow &glow);    // Live TV's lights: its categories or its split view
    void showDashboard();
    void goLive();  // as the sidebar's Live TV does: also tells the host

    // Small channel logos for Search rows and the Guide's channel column: lookup returns the cached pixmap or a null one, request
    // fetches it, and the host calls rowLogoArrived when it lands.
    void setRowLogoSource(LogoLookup lookup, LogoRequest request);
    void rowLogoArrived(const QString &url);
    void setGuideChannels(const QList<Stream> &channels);
    void setGuideProgrammes(qint64 streamId, const QList<Programme> &programmes);
    void setGuideCurrent(std::optional<qint64> streamId);

    // Every setter that builds widgets remembers what it last built and returns early when a Home revisit passes the same data again:
    // the host re-sends everything on each visit. Values that change without changing the tile ("5m ago") are updated in place.
    void setProfiles(const QList<config::Profile> &profiles, const QString &activeName);
    void setActiveMeta(std::optional<int> categories);
    void setContinue(const QString &name, const QString &subtitle = {}, std::optional<qint64> number = std::nullopt);
    void setContinueLogo(const QString &url);
    void setNowNext(const QString &now, const QString &next, double fraction, std::optional<qint64> start = std::nullopt,
                    std::optional<qint64> end = std::nullopt);
    void setTrending(const QString &category, const QList<Stream> &items);
    void setStats(std::optional<int>, std::optional<int>, int, int) {}  // the Spotlight dashboard has no stats row
    void setRecent(const QList<std::pair<Stream, QString>> &items);
    void setFavorites(const QList<Stream> &streams);
    void setSearchIndex(const QList<Stream> &streams);
    void setSearchCategories(const QList<Category> &categories);
    void refreshSearch();  // re-runs the current query, after the channel index or the categories arrive
    void setFormat(const QString &format);
    void setLowLatency(bool on);
    void setAccent(const QString &key);
    void setDecoder(const QString &text, bool hardware);
    // active and max: the connection counts, empty when unknown.
    void setAccount(const QString &name, const QString &status, const QString &expires, const QString &active, const QString &max,
                    std::optional<int> daysLeft = std::nullopt);  // daysLeft: expiry::daysLeft, nothing when it never ends

    // For the photographs and benches: the pages as the Python harnesses reach them.
    QWidget *page(int index) const;
    int currentPage() const;
    EpgGuide *guide() const { return m_guide; }
    QLineEdit *searchInput() const { return m_searchInput; }
    QScrollArea *dashboardScroll() const { return m_dashScroll; }
    QScrollArea *favoritesScroll() const;
    void openSearch();
    void openFavorites();
    void openGuide();
    void openSettings();

signals:
    void profileChosen(const config::Profile &profile);
    void addProfileRequested();
    void editProfileRequested(const config::Profile &profile);
    void removeProfileRequested();
    void deleteProfileRequested(const config::Profile &profile);  // a right-click on a playlist card
    void continueRequested();
    void favoriteToggled();  // the featured stream's favourite
    void liveTvRequested();
    void homeRequested();  // the sidebar's Home was clicked: refresh the dashboard
    void channelChosen(const Stream &stream);
    void categoryOpened(const Category &category);  // open in Live TV, from search
    void searchIndexRequested();                    // ask the host for the full channel list
    void guideRequested();                          // the TV Guide opened: load its channels
    void guideEpgRequested(qint64 streamId);        // one channel's EPG, lazily
    void formatChanged(const QString &format);      // "ts" or "m3u8"
    void lowLatencyChanged(bool on);
    void accentChanged(const QString &key);
    void checkUpdatesRequested();
    void accountRequested();
    void hotkeysRequested();

protected:
    void resizeEvent(QResizeEvent *event) override;
    bool eventFilter(QObject *watched, QEvent *event) override;

private:
    friend class HomePageProbe;  // the photograph and scroll benches reach these parts (bench/home_probe.h)

    // The sidebar
    QWidget *buildSidebar(const QString &version);
    void onNavHome();
    void onCollapseClicked();
    void toggleCollapsed(bool animate = false);
    void setBrandVisible(bool on, bool fade = false);
    void beginFoldCover(int target);
    QList<QRect> foldPins(QWidget *page);
    void endFoldCover();
    void onSidebarWidth(double width);
    void onSidebarAnimDone();
    void showPage(int index);
    void syncRoom();
    void trackScroll(QScrollArea *scroll, int page);

    // The pages
    QWidget *buildContent();
    QWidget *buildDashboard();
    void buildHeaderTools();
    void syncHeaderTools();
    QWidget *buildFavoritesPage();
    QWidget *buildSearchPage();
    QWidget *buildSettingsPage();
    void onHeroClicked();
    void openProfileMenu();
    void relayoutFavorites(bool force = false);

    // Search
    void onSearchText(const QString &text);
    void showSearchState(const QString &query);
    void setSearchFilter(const QString &key);
    void moveSearchSel(int step);
    void selectSearchRow(int index);
    void onSearchRowFocused(home::SearchRow *row);
    struct SearchKey {
        QString key;  // the lowercase cleaned name
        home::SearchHit hit;
    };
    const QList<SearchKey> &searchPool(const QString &kind);
    void bumpSearchSource(const QString &source);
    void runSearch();
    void requestSearchLogos();
    void restoreSearchScroll(QPointer<home::SearchRow> row, int value);
    QWidget *searchGroupHeader(const QString &label, const QString &kind, int shown, int total, const QString &filter);
    void onSearchRow(const home::SearchHit &hit);

    // Settings and playlists
    void emitEditActive();
    void onAccentClicked(const QString &key);
    void rebuildPlaylists();
    QString playlistMeta(const config::Profile &profile, bool isActive) const;
    QWidget *makePlaylistCard(const config::Profile &profile);
    void openPlaylistMenu(const config::Profile &profile, const QPoint &globalPos);
    QWidget *makeAddCard();

    // Carousel tiles
    home::TileCard *makeTile(const Stream &item, const QString &when, const QString &section);
    void updateCard(home::TileCard *card, const Stream &item, const QString &when);
    std::pair<QList<home::TileCard *>, QList<home::TileCard *>> reuseCards(const QList<QPointer<home::TileCard>> &oldCards,
                                                                           const QList<std::pair<Stream, QString>> &rows, const QString &section);
    QList<QPointer<home::TileCard>> refillStrip(QHBoxLayout *strip, const QList<QPointer<home::TileCard>> &oldCards,
                                                const QList<std::pair<Stream, QString>> &rows, const QString &section);
    static void setTileTip(home::TileCard *card, const Stream &item);
    void retryLogos(const QList<QPointer<home::TileCard>> &cards, const QString &section);
    void retabDashboard();
    void bumpGen(const QString &section);
    void requestLogo(const QString &url, QPointer<QObject> target, std::function<void(const QPixmap &)> apply, const QString &section);

    LogoLoader m_logoLoader;
    // One generation counter per section: a rebuild only voids its own late logo results.
    QHash<QString, int> m_logoGen;
    bool m_collapsed = false;
    // Live TV folds the sidebar to icons, since its pages want the width, and unfolds it on the way out, unless the user toggled the
    // sidebar themselves while on Live TV.
    bool m_liveFolded = false;

    QList<config::Profile> m_profiles;
    QString m_activeName;
    std::optional<int> m_activeCategories;
    QList<Stream> m_favorites;
    QList<QPointer<home::TileCard>> m_favTiles;
    int m_favCols = 0;
    int m_favTileW = 0;
    QList<std::pair<Stream, QString>> m_recent;
    QList<Stream> m_searchIndex;
    bool m_hasSearchIndexSrc = false;
    QList<Stream> m_searchIndexSrc;  // what the host sent last: an identical list again changes nothing
    QList<Stream> m_searchFallback;
    QList<Category> m_searchCategories;
    QString m_searchFilter = QStringLiteral("all");
    // Precomputed lowercase search keys per kind, and what each was built from: rebuilt only when that changes.
    QHash<QString, QList<SearchKey>> m_searchKeys;
    QHash<QString, QString> m_searchKeySrc;  // the source and its version each kind's keys were built from
    QHash<QString, int> m_searchSrcVersion;  // bumped whenever a source list is replaced
    QList<QPointer<home::SearchRow>> m_searchRows;
    LogoLookup m_rowLogoLookup;
    LogoRequest m_rowLogoRequest;
    int m_searchSel = -1;
    std::optional<std::pair<QString, QString>> m_searchLast;  // the query and filter shown

    QList<QPointer<QWidget>> m_playlistCards;
    QList<QPointer<home::TileCard>> m_recentCards;
    QList<QPointer<home::TileCard>> m_favCards;
    QList<QPointer<home::TileCard>> m_trendCards;
    // What each setter last built, by section: a revisit with the same data skips the rebuild.
    QHash<QString, QString> m_built;
    QString m_featuredName;

    // The sidebar
    FoldCover *m_foldCover = nullptr;
    QFrame *m_sidebar = nullptr;
    motion::ClockAnimation *m_sidebarAnim = nullptr;
    QWidget *m_brandBox = nullptr;
    QGraphicsOpacityEffect *m_brandFx = nullptr;
    motion::ClockAnimation *m_brandFade = nullptr;
    QButtonGroup *m_navGroup = nullptr;
    NavButton *m_navHome = nullptr;
    NavButton *m_navLive = nullptr;
    NavButton *m_navFav = nullptr;
    NavButton *m_navSearch = nullptr;
    NavButton *m_navSettings = nullptr;
    QList<NavButton *> m_navButtons;
    QLabel *m_verLabel = nullptr;
    NavPill *m_navPill = nullptr;
    QStackedWidget *m_stack = nullptr;
    QWidget *m_livePlaceholder = nullptr;

    // The dashboard
    QScrollArea *m_dashScroll = nullptr;
    home::SpotlightHero *m_hero = nullptr;
    home::HeaderToolsBox *m_headerTools = nullptr;
    home::Clickable *m_searchPill = nullptr;
    home::Clickable *m_profileChip = nullptr;
    QLabel *m_searchIcon = nullptr;
    QLabel *m_profileAvatar = nullptr;
    QLabel *m_profileName = nullptr;
    QLabel *m_profileCaret = nullptr;
    home::SectionHeader *m_recentSection = nullptr;
    QScrollArea *m_recentRow = nullptr;
    QHBoxLayout *m_recentStrip = nullptr;
    QWidget *m_recentBlock = nullptr;
    home::SectionHeader *m_favSection = nullptr;
    QScrollArea *m_favRow = nullptr;
    QHBoxLayout *m_favStrip = nullptr;
    EmptyState *m_favEmpty = nullptr;
    home::SectionHeader *m_trendSection = nullptr;
    QScrollArea *m_trendRow = nullptr;
    QHBoxLayout *m_trendStrip = nullptr;
    QWidget *m_trendBlock = nullptr;
    QScrollArea *m_playlistRow = nullptr;
    QHBoxLayout *m_playlistStrip = nullptr;

    // Favorites
    home::ResizeScroll *m_favScroll = nullptr;
    QLabel *m_favPageSub = nullptr;
    QGridLayout *m_favGrid = nullptr;
    EmptyState *m_favPageEmpty = nullptr;

    // Search
    QLineEdit *m_searchInput = nullptr;
    QTimer *m_searchTimer = nullptr;
    QHash<QString, QPushButton *> m_filterChips;
    QButtonGroup *m_filterGroup = nullptr;
    QLabel *m_searchCount = nullptr;
    EmptyState *m_searchHint = nullptr;
    QWidget *m_resultsHost = nullptr;
    QVBoxLayout *m_resultsBox = nullptr;
    QScrollArea *m_resultsScroll = nullptr;
    QTimer *m_searchLogoTimer = nullptr;

    // Settings
    QLabel *m_accAvatar = nullptr;
    QLabel *m_accName = nullptr;
    QFrame *m_accPill = nullptr;
    QLabel *m_accPillDot = nullptr;
    QLabel *m_accPillText = nullptr;
    QWidget *m_accMeta = nullptr;  // a MetaFlow
    home::ToggleSwitch *m_chkHls = nullptr;
    home::ToggleSwitch *m_chkLowLat = nullptr;
    QFrame *m_decPill = nullptr;
    QLabel *m_decIcon = nullptr;
    QLabel *m_decText = nullptr;
    QLabel *m_decHint = nullptr;
    QButtonGroup *m_accentGroup = nullptr;
    QHash<QString, QAbstractButton *> m_accentSwatches;
    QLabel *m_accentLabel = nullptr;
    QAbstractButton *m_btnRemove = nullptr;

    EpgGuide *m_guide = nullptr;
    QScrollArea *m_settingsScroll = nullptr;
    ambient::Glow m_liveGlow = ambient::Glow::at(50, 8, 1.4);
};
