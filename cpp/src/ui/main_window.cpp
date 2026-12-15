#include "ui/main_window.h"
#include "ui/multi_screen.h"

#include "ui/ambient.h"

#include "appclock.h"
#include "expiry.h"

#include "jsonutil.h"
#include "logging.h"
#include "perf_trace.h"
#include "player/controller.h"
#include "player/gl_widget.h"
#include "ui/channel_delegate.h"
#include "ui/dialogs.h"
#include "ui/home_page.h"
#include "ui/icons.h"
#include "ui/image_cache.h"
#include "ui/login.h"
#include "ui/menus.h"
#include "ui/motion.h"
#include "ui/textfmt.h"
#include "ui/theme.h"
#include "ui/titlebar.h"
#include "ui/update_dialog.h"
#include "ui/video_container.h"
#include "ui/widgets.h"
#include "ui/workers.h"
#include "updater.h"

#include <QAbstractItemView>
#include <QAbstractSpinBox>
#include <QAction>
#include <QApplication>
#include <QDrag>
#include <QMimeData>
#include <QCloseEvent>
#include <QCursor>
#include <QDateTime>
#include <QElapsedTimer>
#include <QFrame>
#include <QHBoxLayout>
#include <QImage>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QListWidget>
#include <QLocale>
#include <QMenu>
#include <QMouseEvent>
#include <QPainter>
#include <QPalette>
#include <QPlainTextEdit>
#include <QRegularExpression>
#include <QScreen>
#include <QScrollBar>
#include <QStackedWidget>
#include <QStyleOptionButton>
#include <QTextEdit>
#include <QThreadPool>
#include <QVBoxLayout>
#include <QWindow>
#include <QWindowStateChangeEvent>

#include <windows.h>
#undef MONO_FONT  // wingdi.h's, not the theme's

#include <algorithm>
#include <cmath>
#include <numeric>

namespace {

const auto FAV_CAT = QStringLiteral("__favorites__");  // the sentinel category id for the Favorites pseudo-category
const auto RECENT_CAT = QStringLiteral("__recent__");  // and for the Recently watched one
bool isPseudoCat(const QString &id)
{
    return id == FAV_CAT || id == RECENT_CAT;
}

constexpr int ROW_PREFETCH = 4;          // rows above and below the viewport that also get EPG and logos
constexpr int VISIBLE_DEBOUNCE_MS = 120;  // scroll and resize settle time before fetching
constexpr int FILTER_DEBOUNCE_MS = 150;  // typing settle time before re-filtering
constexpr int EPG_MAX_INFLIGHT = 4;      // concurrent row getShortEpg calls, on the shared pool
constexpr double EPG_EMPTY_TTL = 600;    // s to trust an empty or failed EPG answer before refetching
constexpr int ICON_CACHE_MAX = 600;      // downscaled row logos kept
constexpr int CARD_LOGO_EDGE = 1280;     // the longest edge kept for dashboard and backdrop art
constexpr qint64 CARD_CACHE_BYTES = 96 * 1024 * 1024;  // the decoded-size budget for that art
constexpr double FETCH_STALE_S = 30.0;   // an in-flight marker older than this is presumed lost
constexpr int ART_PRIORITY = 1;          // the image pool's priority for the now-playing card's art; other art is 0

// Answers from the provider's catalogue are reused for this long, so hopping between categories and pages doesn't refetch them. Only
// successes are cached, and everything goes on a profile switch.
constexpr double CACHE_TTL_LIVE_S = 10 * 60;
constexpr int CACHE_MAX_ENTRIES = 48;
constexpr int GUIDE_LIMIT = 1500;  // channels handed to the TV Guide, which paints lazily
constexpr int HOME_SAMPLE = 18;    // tiles on Home's "From {category}" shelf
constexpr double HERO_EPG_TTL_S = 60.0;  // a Home revisit reuses the hero's now and next this long
constexpr int SAVE_DEBOUNCE_MS = 1500;   // config.toml and recent.json write coalescing
const QSize MIN_WINDOW(900, 580);        // the sidebar, the channel column and a usable video stage
// The PiP floor: below the PiP resize handles' own minimum, so they stay the real limit. Non-zero on purpose: a 0x0 minimum hands the floor
// back to the layout, which still sizes for the hidden chrome.
const QSize PIP_MIN_WINDOW(160, 90);
constexpr int CAPTION_BTNS_W = 3 * 46;  // the minimize, maximize and close cluster in the title bar
constexpr int TITLEBAR_H = 56;
// The split view's frame: the design's 56 px page gutter on the left, 44 on the right, 24 under the header, and the gap between the
// picture and the channel pane.
const QMargins SPLIT_MARGINS(56, 24, 44, 0);
constexpr int SPLIT_GAP = 52;
const QMargins DUAL_PANE_MARGINS(32, 14, 32, 0);  // the channel pane under two screens
constexpr int DUAL_PANE_MIN = 200;                // its least height: the header line and two channels

double monotonic()
{
    static const QElapsedTimer clock = [] {
        QElapsedTimer t;
        t.start();
        return t;
    }();
    return static_cast<double>(clock.elapsed()) / 1000.0;
}

double nowSeconds()
{
    return appclock::now();
}

QString cleanOr(const QString &name)
{
    const QString cleaned = textfmt::cleanName(name);
    return cleaned.isEmpty() ? name : cleaned;
}

// Edge-resize grips for the frameless window: a thin, invisible border strip that resizes the window through Qt's native system resize.
class WindowGrip : public QWidget {
public:
    WindowGrip(QWidget *window, Qt::Edges edges, Qt::CursorShape cursor, QWidget *parent) : QWidget(parent), m_window(window), m_edges(edges) { setCursor(QCursor(cursor)); }

protected:
    void mousePressEvent(QMouseEvent *event) override
    {
        if (event->button() == Qt::LeftButton) {
            QWindow *handle = m_window->windowHandle();
            if (handle && handle->startSystemResize(m_edges))
                return;
        }
        QWidget::mousePressEvent(event);
    }

private:
    QWidget *m_window;
    Qt::Edges m_edges;
};

// Routes key presses on a widget to a handler; true means consumed. It gives the Live TV filter box its list-navigation keys.
class KeyFilter : public QObject {
public:
    KeyFilter(QWidget *widget, std::function<bool(QKeyEvent *)> handler) : QObject(widget), m_handler(std::move(handler)) { widget->installEventFilter(this); }

protected:
    bool eventFilter(QObject *, QEvent *event) override { return event->type() == QEvent::KeyPress && m_handler(static_cast<QKeyEvent *>(event)); }

private:
    std::function<bool(QKeyEvent *)> m_handler;
};

// Hands every event on a widget to a handler, which returns true to eat it.
class EventHook : public QObject {
public:
    EventHook(QWidget *widget, std::function<bool(QEvent *)> handler) : QObject(widget), m_handler(std::move(handler)) { widget->installEventFilter(this); }

protected:
    bool eventFilter(QObject *, QEvent *event) override { return m_handler(event); }

private:
    std::function<bool(QEvent *)> m_handler;
};

// Calls back whenever a widget is shown. The channel list is usually populated while another page is on screen, with nothing visible to
// fetch EPG and logos for, so the fetch has to re-run when Live TV appears.
class ShowHook : public QObject {
public:
    ShowHook(QWidget *widget, std::function<void()> callback) : QObject(widget), m_callback(std::move(callback)) { widget->installEventFilter(this); }

protected:
    bool eventFilter(QObject *, QEvent *event) override
    {
        if (event->type() == QEvent::Show)
            m_callback();
        return false;
    }

private:
    std::function<void()> m_callback;
};

// The worker-thread half of a logo fetch: the downscaled copy from the disk cache, else download, decode, downscale to maxEdge on the long
// side and cache it. QImage is safe off the GUI thread and QPixmap isn't, so the GUI thread only pays QPixmap::fromImage, never holds a
// full-resolution decode and never touches the disk. A null image if there's none.
QImage fetchImage(const QString &url, const std::shared_ptr<xtream::HttpSession> &session, int maxEdge)
{
    if (const std::optional<QImage> cached = image_cache::load(url, maxEdge))
        return *cached;
    xtream::HttpSession::Options options;
    options.connectTimeout = 8.0;
    options.readTimeout = 8.0;
    const xtream::HttpResult result = session->get(url, options);
    if (!result.ok() || result.status >= 400)
        return {};
    const QString lower = url.toLower();
    const bool imageName = lower.endsWith(QLatin1String(".png")) || lower.endsWith(QLatin1String(".jpg")) || lower.endsWith(QLatin1String(".jpeg")) || lower.endsWith(QLatin1String(".gif"))
        || lower.endsWith(QLatin1String(".webp"));
    if (!result.contentType.contains(QLatin1String("image")) && !imageName)
        return {};
    if (result.body.isEmpty())
        return {};
    QImage image;
    if (!image.loadFromData(result.body) || image.isNull())
        return {};
    if (qMax(image.width(), image.height()) > maxEdge) {
        image = image.scaled(maxEdge, maxEdge, Qt::KeepAspectRatio, Qt::SmoothTransformation);
        image_cache::store(url, maxEdge, image);
    } else {
        image_cache::store(url, maxEdge, image, result.body);  // as downloaded
    }
    return image;
}

struct EpgRow {
    qint64 start;
    qint64 stop;
    QString title;
};

// Short-EPG listings decoded and sorted.
QList<EpgRow> epgRows(const QJsonArray &listings)
{
    QList<EpgRow> rows;
    for (const QJsonValue &value : listings) {
        if (!value.isObject())
            continue;
        const QJsonObject item = value.toObject();
        const std::optional<qint64> start = jsonutil::toInt(item[QLatin1String("start_timestamp")]);
        const std::optional<qint64> stop = jsonutil::toInt(item[QLatin1String("stop_timestamp")]);
        if (start && stop)
            rows.append(EpgRow{*start, *stop, xtream::decodeEpgText(item[QLatin1String("title")])});
    }
    std::sort(rows.begin(), rows.end(), [](const EpgRow &a, const EpgRow &b) { return std::tie(a.start, a.stop, a.title) < std::tie(b.start, b.stop, b.title); });
    return rows;
}

QString hhmm(qint64 timestamp)
{
    return QDateTime::fromSecsSinceEpoch(timestamp).toString(QStringLiteral("HH:mm"));
}

struct NowProgramme {
    QString title;
    QString start;
    QString end;
    double fraction = 0.0;
};

NowProgramme nowProgramme(const QJsonArray &listings)
{
    const qint64 now = appclock::nowSecs();
    const QList<EpgRow> rows = epgRows(listings);
    for (const EpgRow &row : rows) {
        if (row.start <= now && now < row.stop) {
            const double fraction = row.stop > row.start ? static_cast<double>(now - row.start) / static_cast<double>(row.stop - row.start) : 0.0;
            return {row.title, hhmm(row.start), hhmm(row.stop), qBound(0.0, fraction, 1.0)};
        }
    }
    return {};
}

struct NowNext {
    QString now;
    QString next;
    double fraction = 0.0;
    std::optional<qint64> start;
    std::optional<qint64> stop;
};

NowNext parseNowNext(const QJsonArray &listings)
{
    const QList<EpgRow> rows = epgRows(listings);
    if (rows.isEmpty())
        return {};
    const qint64 now = appclock::nowSecs();
    const EpgRow *current = nullptr;
    const EpgRow *upcoming = nullptr;
    for (qsizetype i = 0; i < rows.size(); ++i) {
        const EpgRow &row = rows.at(i);
        if (row.start <= now && now < row.stop) {
            current = &row;
            if (i + 1 < rows.size())
                upcoming = &rows.at(i + 1);
            break;
        }
    }
    if (!current) {
        for (const EpgRow &row : rows) {
            if (row.start >= now) {
                upcoming = &row;
                break;
            }
        }
    }
    if (current) {
        const double fraction = current->stop > current->start ? static_cast<double>(now - current->start) / static_cast<double>(current->stop - current->start) : 0.0;
        return {current->title, upcoming ? upcoming->title : QString(), qBound(0.0, fraction, 1.0), current->start, current->stop};
    }
    if (upcoming)
        return {QString(), upcoming->title, 0.0, std::nullopt, std::nullopt};
    return {};
}

// A saved favorite or history row as a Stream, or nothing if the row is unusable. Callers skip those.
std::optional<Stream> dictToStream(const QJsonValue &value)
{
    if (!value.isObject())
        return std::nullopt;
    const QJsonObject d = value.toObject();
    const std::optional<qint64> id = jsonutil::toInt(d[QLatin1String("id")]);
    if (!id || *id <= 0)
        return std::nullopt;
    const auto textOrEmpty = [&d](const char *key) {
        const QJsonValue v = d[QLatin1String(key)];
        if (v.isNull() || v.isUndefined() || (v.isString() && v.toString().isEmpty()))
            return QString();
        return jsonutil::str(v);
    };
    Stream stream;
    stream.id = *id;
    stream.name = jsonutil::strOr(d[QLatin1String("name")], {});
    stream.category = jsonutil::strOr(d[QLatin1String("category")], {});
    const QJsonValue icon = d[QLatin1String("icon")];
    stream.icon = icon.isString() ? icon.toString() : QString();
    stream.epgId = textOrEmpty("epg_id");
    stream.kind = jsonutil::strOr(d[QLatin1String("kind")], QStringLiteral("live"));
    const QJsonValue num = d[QLatin1String("num")];
    if (num.isDouble() && num.toDouble() == std::floor(num.toDouble()))
        stream.num = static_cast<qint64>(num.toDouble());
    stream.categoryId = textOrEmpty("category_id");
    return stream;
}

QJsonObject streamToDict(const Stream &s)
{
    const auto orNull = [](const QString &text) { return text.isEmpty() ? QJsonValue() : QJsonValue(text); };
    return QJsonObject{{QLatin1String("id"), s.id},
                       {QLatin1String("name"), s.name},
                       {QLatin1String("category"), s.category},
                       {QLatin1String("icon"), orNull(s.icon)},
                       {QLatin1String("epg_id"), orNull(s.epgId)},
                       {QLatin1String("kind"), s.kind},
                       {QLatin1String("num"), s.num ? QJsonValue(*s.num) : QJsonValue()},
                       {QLatin1String("category_id"), orNull(s.categoryId)}};
}

QString relativeTime(qint64 timestamp)
{
    if (timestamp == 0)
        return {};
    const qint64 delta = qMax<qint64>(0, appclock::nowSecs() - timestamp);
    if (delta < 60)
        return QStringLiteral("just now");
    if (delta < 3600)
        return QStringLiteral("%1m ago").arg(delta / 60);
    if (delta < 86400)
        return QStringLiteral("%1h ago").arg(delta / 3600);
    return QStringLiteral("%1d ago").arg(delta / 86400);
}

// Xtream's exp_date is a Unix timestamp, or null for unlimited.
QString formatExpiry(const QJsonValue &exp)
{
    const QString text = exp.isNull() || exp.isUndefined() ? QString() : jsonutil::str(exp);
    if (text.isEmpty() || text == QLatin1String("null") || text == QLatin1String("0"))
        return QStringLiteral("Never (unlimited)");
    const std::optional<qint64> when = jsonutil::toInt(exp);
    if (!when)
        return text;
    return QLocale(QLocale::English).toString(QDateTime::fromSecsSinceEpoch(*when), QStringLiteral("dd MMM yyyy, HH:mm"));
}

// A channel name without its quality and feed tags, so the copies of one channel compare equal: "BEIN SPORTS 1 4k+", "beIN Sports 1 HD" and
// "BEIN SPORTS 1 4k" all become "bein sport 1".
QString feedKey(const QString &name)
{
    static const QRegularExpression spacedK(QStringLiteral("\\b([48])\\s+k\\b"), QRegularExpression::UseUnicodePropertiesOption);
    static const QRegularExpression nonWord(QStringLiteral("[^\\w]+"), QRegularExpression::UseUnicodePropertiesOption);
    static const QSet<QString> noise = {QStringLiteral("4k"),  QStringLiteral("uhd"),  QStringLiteral("fhd"),  QStringLiteral("hd"),   QStringLiteral("sd"),     QStringLiteral("hevc"),
                                        QStringLiteral("h265"), QStringLiteral("h264"), QStringLiteral("hdr"),  QStringLiteral("8k"),   QStringLiteral("raw"),    QStringLiteral("backup"),
                                        QStringLiteral("plus"), QStringLiteral("vip"),  QStringLiteral("low"),  QStringLiteral("multi"), QStringLiteral("audio")};
    QString low = textfmt::casefold(textfmt::cleanName(name));
    low.replace(spacedK, QStringLiteral("\\1k"));
    low.replace(nonWord, QStringLiteral(" "));
    QStringList words;
    const QStringList raw = low.split(QLatin1Char(' '), Qt::SkipEmptyParts);
    for (const QString &word : raw) {
        const QString normal = word == QLatin1String("sports") ? QStringLiteral("sport") : word;
        if (!noise.contains(normal))
            words << normal;
    }
    return words.join(QLatin1Char(' '));
}

template <class T>
void lruInsert(std::list<std::pair<QString, T>> &list, QHash<QString, typename std::list<std::pair<QString, T>>::iterator> &index, const QString &key, const T &value)
{
    const auto found = index.constFind(key);
    if (found != index.constEnd())
        list.erase(found.value());
    list.emplace_back(key, value);
    index.insert(key, std::prev(list.end()));
}

}  // namespace

struct MainWindow::EpgEntry {
    std::optional<QString> title;
    double until = 0.0;
    std::optional<EpgLine> info;
};

struct MainWindow::CardWaiter {
    double started = 0.0;
    QList<std::function<void(const QPixmap &)>> callbacks;
    workers::JobId job = 0;
};

struct MainWindow::CatalogEntry {
    double at = 0.0;
    QList<Stream> data;
};

// ---------------------------------------------------------------------------- ElidingButton --- //
ElidingButton::ElidingButton(QWidget *parent) : QPushButton(parent)
{
    QSizePolicy policy = sizePolicy();
    policy.setHorizontalPolicy(QSizePolicy::Ignored);  // the full name's sizeHint can't push the count and caret out of the column
    setSizePolicy(policy);
}

void ElidingButton::setFullText(const QString &text)
{
    m_full = text;
    fit();
}

void ElidingButton::fit()
{
    QStyleOptionButton option;
    initStyleOption(&option);
    // The QSS box, border and padding, is outside the contents rect.
    const int avail = style()->subElementRect(QStyle::SE_PushButtonContents, &option, this).width();
    const QString shown = fontMetrics().elidedText(m_full, Qt::ElideRight, qMax(0, avail));
    if (shown != text())
        setText(shown);
    const QString tip = shown != m_full ? m_full : QString();
    if (tip != toolTip())
        setToolTip(tip);
}

void ElidingButton::resizeEvent(QResizeEvent *event)
{
    QPushButton::resizeEvent(event);
    fit();
}

void ElidingButton::changeEvent(QEvent *event)
{
    QPushButton::changeEvent(event);
    if (event->type() == QEvent::FontChange || event->type() == QEvent::StyleChange)
        fit();  // the QSS font and padding arrive with polish
}

// -------------------------------------------------------------------------------- MainWindow --- //
MainWindow::MainWindow(config::Config *config, std::shared_ptr<xtream::XtreamClient> client)
    : m_config(config),
      m_client(std::move(client)),
      m_streamFormat(config->player.streamFormat.isEmpty() ? QStringLiteral("ts") : config->player.streamFormat),
      m_iconSession(xtream::makeSession()),
      m_catalogCache(new std::list<std::pair<QString, CatalogEntry>>),
      m_epgCache(new QHash<qint64, EpgEntry>)
{
    // Profiles, the saved IPTV accounts. main guarantees one active profile.
    m_profiles = config::loadProfiles();
    if (const config::Profile *active = config::getActiveProfile(m_profiles, *config))
        m_activeProfile = *active;

    // Favorites are per profile: stream ids differ between providers.
    m_favorites = loadFavoriteStreams(profileName());
    for (const Stream &stream : std::as_const(m_favorites))
        m_favIds.insert(stream.id);

    // The history, per profile, written through a short debounce so fast zapping isn't a file write per key.
    loadRecent(profileName());
    m_recentSaveTimer.setSingleShot(true);
    m_recentSaveTimer.setInterval(SAVE_DEBOUNCE_MS);
    connect(&m_recentSaveTimer, &QTimer::timeout, this, &MainWindow::flushRecent);
    // config.toml, the player's preferences and last channel, saved when they change, so a crash or kill keeps them.
    m_configSaveTimer.setSingleShot(true);
    m_configSaveTimer.setInterval(SAVE_DEBOUNCE_MS);
    connect(&m_configSaveTimer, &QTimer::timeout, this, &MainWindow::flushConfig);

    // Restore targets, resolved after the relevant fetch completes.
    if (!config->state.lastCategoryId.isEmpty())
        m_pendingRestoreCat = config->state.lastCategoryId;
    if (config->state.lastStreamId != 0)
        m_pendingRestoreStream = config->state.lastStreamId;

    // A frameless window: the design replaces the OS title bar with its own. The maximize key sizes it to the available geometry itself; a
    // snap (syncSnap) is Windows' own, and frameless::handleMessage keeps its maximize off the taskbar.
    setWindowFlag(Qt::FramelessWindowHint, true);
    // It can hold focus itself, at startup and on clicks on empty chrome, so the media hotkeys work without parking focus on a sidebar button.
    setFocusPolicy(Qt::ClickFocus);

    resize(1500, 800);
    setMinimumSize(MIN_WINDOW);  // the sidebar and channel column are fixed-width: without a floor the video could be squeezed to nothing
    updateTitle();

    m_videoWidget = new MpvGlWidget(buildMpvOptions(config->player));
    perf_trace::mark("mw_mpv_created");
    m_controller = new PlayerController(m_videoWidget->mpv(), &config->player, this);
    m_videoContainer = new VideoContainer(m_videoWidget, m_controller);
    connect(m_videoContainer, &VideoContainer::fullscreenRequested, this, [this] { setFullscreenMode(!m_isFullscreen); });
    connect(m_videoContainer, &VideoContainer::pipRequested, this, [this] { setPipMode(!m_isPip); });
    connect(m_videoContainer, &VideoContainer::skipBackRequested, this, [this] { zap(-1); });
    connect(m_videoContainer, &VideoContainer::skipForwardRequested, this, [this] { zap(1); });
    m_videoContainer->setFocusPolicy(Qt::StrongFocus);
    m_screens = new MultiScreen(m_videoContainer);
    connect(m_screens, &MultiScreen::streamDropped, this, &MainWindow::onStreamDropped, Qt::QueuedConnection);  // not inside the drag's own loop
    connect(m_screens, &MultiScreen::selectedChanged, this, [this] { m_listChan->viewport()->update(); });

    buildUi();
    perf_trace::mark("mw_ui_built");
    wireController();

    loadCategories();
    // Resume the last channel straight away; show Home only when there's none.
    if (config->state.lastStreamId != 0) {
        showPlayer();
        // Idle video beside a list that's still loading read as broken.
        m_videoContainer->showStatus(QStringLiteral("Loading channels…"));
    } else {
        showHome();
    }
    // Quietly check for a newer release a few seconds after launch.
    if (!perf_trace::hidden())
        QTimer::singleShot(4000, this, [this] { checkForUpdates(true); });
}

MainWindow::~MainWindow()
{
    delete m_catalogCache;
    delete m_epgCache;
}

QListWidget *MainWindow::channelList() const
{
    return m_listChan;
}

void MainWindow::showEvent(QShowEvent *event)
{
    QMainWindow::showEvent(event);
    // Every show, as new window flags (PiP, the hidden runs) can re-create the native window without the snap styles.
    syncSnap();
    perf_trace::mark("show_event");
    if (!m_shown) {
        m_shown = true;
        // The next event-loop turn: show has set up the video surface by then.
        if (!m_holdStart)
            QTimer::singleShot(0, this, &MainWindow::afterShow);
    }
}

void MainWindow::showForStart()
{
    if (!m_perfHideDone) {
        m_perfHideDone = true;
        perf_trace::hide(this);
    }
    const bool again = m_shown;
    perf_trace::mark("show_called");
    show();
    perf_trace::mark(again ? "window_reshown" : "window_shown");
}

void MainWindow::showEarly()
{
    m_holdStart = true;
    showForStart();
}

void MainWindow::hideForDialog()
{
    hide();
    perf_trace::mark("window_hidden_for_dialog");
}

void MainWindow::startAfterSignIn()
{
    if (!m_holdStart)
        return;
    m_holdStart = false;
    if (m_shown)
        QTimer::singleShot(0, this, &MainWindow::afterShow);
}

void MainWindow::setAccountInfo(const std::optional<QJsonObject> &userInfo)
{
    m_userInfo = userInfo;
    updateAccountCard();
}

void MainWindow::closeUnshown()
{
    close();
    deleteLater();
}

void MainWindow::adoptFixedProfile(const QList<config::Profile> &profiles, const config::Profile &profile, std::shared_ptr<xtream::XtreamClient> client, const std::optional<QJsonObject> &userInfo)
{
    m_profiles = profiles;
    applyProfile(profile, std::move(client), userInfo, true);
}

// ------------------------------------------------------------------------------ construction --- //
void MainWindow::buildUi()
{
    // m_listCat stays alive as a headless data model, categories and the current selection: it's never added to a layout or shown. The visible
    // UI is the category grid, which drives the same currentRow, currentItemChanged, onCategoryChanged path.
    m_listCat = new QListWidget(this);
    m_listCat->setUniformItemSizes(true);
    m_listCat->setIconSize(QSize(20, 20));
    connect(m_listCat, &QListWidget::currentItemChanged, this, [this](QListWidgetItem *current) {
        onCategoryChanged(current);
        syncCatButtonText(current);
    });
    m_listCat->hide();

    m_edFilter = new QLineEdit;
    m_edFilter->setObjectName(QStringLiteral("Filter"));
    m_edFilter->setPlaceholderText(QStringLiteral("Filter channels…"));
    m_edFilter->setClearButtonEnabled(true);
    // Debounced: re-filtering a 15k-row list per keystroke made typing lag.
    m_filterTimer.setSingleShot(true);
    m_filterTimer.setInterval(FILTER_DEBOUNCE_MS);
    connect(&m_filterTimer, &QTimer::timeout, this, &MainWindow::applyChannelFilter);
    connect(m_edFilter, &QLineEdit::textChanged, this, [this] { m_filterTimer.start(); });
    // Up, Down, PgUp and PgDn move the list cursor, Enter plays it, Esc clears: otherwise QLineEdit ignores Up and Down and they reach the
    // window's zap hotkeys, retuning the player while the user is filtering.
    new KeyFilter(m_edFilter, [this](QKeyEvent *event) { return onFilterKey(event); });
    m_edFilter->addAction(ambient::qicon(QStringLiteral("search"), 18), QLineEdit::LeadingPosition);
    QPalette filterPalette = m_edFilter->palette();
    filterPalette.setColor(QPalette::PlaceholderText, QColor(theme::TEXT_FAINT));
    m_edFilter->setPalette(filterPalette);

    // The channel list: plain data items, with ChannelDelegate painting each row. The native ::item chrome is neutralized in the stylesheet, so
    // nothing paints underneath.
    auto *listChan = new FastList(theme::SURFACE_DEEP, kRowPitch);
    m_listChan = listChan;
    m_listChan->setObjectName(QStringLiteral("ChannelList"));
    m_listChan->setUniformItemSizes(true);
    m_listChan->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    m_listChan->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
    m_listChan->verticalScrollBar()->setSingleStep(kRowPitch / 2);
    // Wheel notches glide like the pages do.
    motion::installSmoothScroll(m_listChan);
    m_listChan->setMouseTracking(true);
    m_listChan->viewport()->setAttribute(Qt::WA_Hover, true);
    m_listChan->viewport()->setCursor(Qt::PointingHandCursor);
    m_chanDelegate = new ChannelDelegate({[this](int row) { return streamAtRow(row); },
                                          [this] { return playingLiveId().value_or(0); },
                                          [this](int row) { return rowLogo(row); },
                                          [this](qint64 id) { return m_favIds.contains(id); },
                                          [this](const Stream &stream) { toggleFavorite(stream); },
                                          [this] { return secondLiveId().value_or(0); }},
                                         m_listChan);
    m_listChan->setItemDelegate(m_chanDelegate);
    connect(m_listChan, &QListWidget::itemClicked, this, &MainWindow::onChannelClicked);
    connect(m_listChan, &QListWidget::itemActivated, this, &MainWindow::onChannelClicked);
    m_listChan->setContextMenuPolicy(Qt::CustomContextMenu);
    connect(m_listChan, &QListWidget::customContextMenuRequested, this, &MainWindow::onChannelMenu);
    // A channel dragged out of the list onto the video plays there: the left screen, or the right one, which opens multi-screen.
    new EventHook(m_listChan->viewport(), [this](QEvent *event) { return onChannelListMouse(event); });
    // EPG and logo fetching follows the resting viewport.
    m_visibleTimer.setSingleShot(true);
    m_visibleTimer.setInterval(VISIBLE_DEBOUNCE_MS);
    connect(&m_visibleTimer, &QTimer::timeout, this, &MainWindow::loadVisibleEpg);
    connect(listChan, &FastList::settled, this, &MainWindow::loadVisibleEpg);
    new ShowHook(m_listChan, [this] { m_visibleTimer.start(); });
    // Re-check on-screen rows once a minute, so programme lines roll over to the next show. Expired cache entries are refetched.
    m_epgTick.setInterval(60000);
    connect(&m_epgTick, &QTimer::timeout, this, &MainWindow::scheduleVisibleRefresh);
    connect(&m_epgTick, &QTimer::timeout, m_listChan->viewport(), qOverload<>(&QWidget::update));
    m_epgTick.start();
    // The playing-row marker and selection follow playback wherever it starts.
    connect(m_controller, &PlayerController::channelChanged, this, &MainWindow::onPlayingChanged);

    // The loading, empty, no-match or error state shown in place of the list: the shared EmptyState, a little above the column's centre.
    m_chanState = new QWidget;
    m_chanState->setObjectName(QStringLiteral("ChannelState"));
    auto *stateCol = new QVBoxLayout(m_chanState);
    stateCol->setContentsMargins(12, 0, 12, 48);
    stateCol->setSpacing(0);
    EmptyState::Options stateOptions;
    stateOptions.topMargin = 0;
    m_chanEmpty = new EmptyState(QString(), QString(), QString(), QString(), nullptr, stateOptions);
    connect(m_chanEmpty, &EmptyState::actionClicked, this, &MainWindow::onChannelStateAction);
    // Loading shows where the rows will be, at the top: the design's placeholder rows.
    m_chanSkeleton = new ListSkeleton(QStringLiteral("Loading channels…"));
    m_chanSkeleton->hide();
    stateCol->addSpacing(8);
    stateCol->addWidget(m_chanSkeleton);
    stateCol->addStretch(2);
    stateCol->addWidget(m_chanEmpty);
    stateCol->addStretch(3);
    m_chanStack = new QStackedWidget;
    m_chanStack->addWidget(m_listChan);
    m_chanStack->addWidget(m_chanState);
    // Delayed, so a fast category load never flashes the loading state.
    m_chanLoadingTimer.setSingleShot(true);
    m_chanLoadingTimer.setInterval(180);
    connect(&m_chanLoadingTimer, &QTimer::timeout, this, &MainWindow::showChannelsLoading);

    // The channel pane's header: back to Categories, the category as the provider names it over a quiet meta line, and the in-category filter.
    m_backBtn = new QPushButton(QStringLiteral("Categories"));
    m_backBtn->setObjectName(QStringLiteral("LiveBackBtn"));
    m_backBtn->setIcon(ambient::qicon(QStringLiteral("back"), 18));
    m_backBtn->setIconSize(QSize(18, 18));
    connect(&ambient::room(), &ambient::Room::changed, m_backBtn, [this] { m_backBtn->setIcon(ambient::qicon(QStringLiteral("back"), 18)); });
    m_backBtn->setCursor(Qt::PointingHandCursor);
    m_backBtn->setToolTip(QStringLiteral("All categories (Esc)"));
    connect(m_backBtn, &QPushButton::clicked, this, &MainWindow::showCategories);
    m_backBtn->setSizePolicy(QSizePolicy::Fixed, QSizePolicy::Fixed);
    m_catBtn = new ElidingButton;
    m_catBtn->setObjectName(QStringLiteral("BrowserTitle"));
    m_catBtn->setCursor(Qt::PointingHandCursor);
    m_catBtn->setToolTip(QStringLiteral("All categories"));
    // Provider category names are sometimes Arabic or RTL: forced LTR chrome makes "text-align: left" the physical left edge.
    m_catBtn->setLayoutDirection(Qt::LeftToRight);
    connect(m_catBtn, &QPushButton::clicked, this, &MainWindow::showCategories);
    m_chanCount = new QLabel;
    m_chanCount->setObjectName(QStringLiteral("BrowserMeta"));
    m_chanCount->setTextFormat(Qt::RichText);
    m_edFilter->setMinimumWidth(150);
    // The design's 40 px category name: condensed display type, tight tracking.
    m_catBtn->setFont(theme::display(40, 800, 75, -0.02));
    m_catBtn->setFixedHeight(48);

    // "Categories" over the category's name, then the underline filter with the count at its end.
    auto *header = new QWidget;
    auto *headerCol = new QVBoxLayout(header);
    headerCol->setContentsMargins(13, 0, 12, 14);
    headerCol->setSpacing(0);
    headerCol->addWidget(m_backBtn, 0, Qt::AlignLeft);
    headerCol->addSpacing(8);
    headerCol->addWidget(m_catBtn);
    headerCol->addSpacing(16);
    auto *filterRow = new QHBoxLayout;
    filterRow->setContentsMargins(0, 0, 0, 0);
    filterRow->setSpacing(16);
    filterRow->addWidget(m_edFilter, 1);
    filterRow->addWidget(m_chanCount, 0, Qt::AlignVCenter);
    auto *multiClose = new ambient::FacePushButton(QStringLiteral("Close multi-screen"));
    multiClose->setObjectName(QStringLiteral("MultiScreenClose"));
    multiClose->setProperty("variant", QStringLiteral("face"));
    multiClose->setIconKind(QStringLiteral("close"));
    multiClose->setFixedSize(multiClose->sizeHint());
    multiClose->setFocusPolicy(Qt::NoFocus);
    multiClose->setToolTip(QStringLiteral("Back to one screen (S)"));
    multiClose->hide();
    connect(multiClose, &QPushButton::clicked, this, [this] { setMultiScreen(false); });
    m_multiClose = multiClose;
    filterRow->addWidget(multiClose, 0, Qt::AlignVCenter);
    headerCol->addLayout(filterRow);
    m_paneHeader = headerCol;

    // The left half of the split view: the channel pane. Fullscreen and PiP hide it.
    m_leftPanel = new QWidget;
    m_leftPanel->setObjectName(QStringLiteral("ChannelBrowser"));
    auto *browserCol = new QVBoxLayout(m_leftPanel);
    browserCol->setContentsMargins(0, 0, 0, 0);
    browserCol->setSpacing(0);
    browserCol->addWidget(header);
    browserCol->addWidget(m_chanStack, 1);
    setChannelState(QStringLiteral("loading"));  // categories are fetched at startup

    // The right half: the video at 16:9 with what's on under it.
    m_watchInfo = new WatchInfo(m_controller);
    connect(m_watchInfo, &WatchInfo::favoriteClicked, this, &MainWindow::watchToggleFavorite);
    connect(m_watchInfo, &WatchInfo::fullscreenClicked, this, [this] { setFullscreenMode(!m_isFullscreen); });
    connect(m_watchInfo, &WatchInfo::pipClicked, this, [this] { setPipMode(!m_isPip); });
    connect(m_watchInfo, &WatchInfo::zapRequested, this, &MainWindow::zap);
    connect(m_watchInfo, &WatchInfo::playerChanged, this, [this] {
        m_videoContainer->osd->syncFromController();
        queueConfigSave();
    });
    connect(m_watchInfo, &WatchInfo::multiScreenClicked, this, [this] { setMultiScreen(!m_screens->isDual()); });
    m_watchCol = new WatchColumn(m_screens, m_watchInfo);
    m_videoContainer->setControlsBelow(true);

    // The design's Ambient Live TV: the picture and its controls on the left, the channel pane on the right, both on the room's glow.
    auto *split = new QWidget;
    split->setObjectName(QStringLiteral("Root"));
    m_rootLayout = new QHBoxLayout(split);
    m_rootLayout->setContentsMargins(SPLIT_MARGINS);
    m_rootLayout->setSpacing(SPLIT_GAP);
    m_rootLayout->addWidget(m_watchCol, 1);
    m_rootLayout->addWidget(m_leftPanel, 0);
    new EventHook(split, [this](QEvent *event) {
        if (event->type() == QEvent::Resize)
            fitLiveSplit();
        return false;
    });

    // Live TV's landing page: every category, full page, provider order.
    m_catGrid = new CategoryGrid;
    connect(m_catGrid, &CategoryGrid::categoryChosen, this, &MainWindow::openCategory);
    connect(m_catGrid, &CategoryGrid::channelSearchRequested, this, &MainWindow::searchAllChannels);

    // The Live TV page, categories or the split view, installed into HomePage's persistent-sidebar shell.
    auto *livePage = new QStackedWidget;
    livePage->setObjectName(QStringLiteral("LivePage"));
    livePage->addWidget(m_catGrid);
    livePage->addWidget(split);
    m_liveStack = livePage;
    m_liveSplit = split;

    // The small utility button floating over the video: reload the current channel or toggle HLS.
    auto *gearMenu = new QMenu(this);
    gearMenu->setMinimumWidth(290);
    // A header naming the channel the menu acts on, set on open. Icons in the room's gradient (ambient::qicon), as the design's menus.
    m_gearHeader = addHeader(gearMenu, QString()).second;
    // retry, not a bare re-play, re-emits channelChanged, which hides a "Channel unavailable" panel, and re-arms the watchdog.
    m_actReload = gearMenu->addAction(ambient::qicon(QStringLiteral("reload"), 18), QStringLiteral("Reload channel"));
    connect(m_actReload, &QAction::triggered, this, [this] { m_controller->retry(); });
    m_actGearFav = gearMenu->addAction(ambient::qicon(QStringLiteral("favorite"), 18), QStringLiteral("Add to Favorites"));
    connect(m_actGearFav, &QAction::triggered, this, &MainWindow::gearToggleFavorite);
    m_actHls = gearMenu->addAction(ambient::qicon(QStringLiteral("filter"), 18), QStringLiteral("Use HLS (.m3u8) stream"));
    m_actHls->setCheckable(true);
    m_actHls->setChecked(m_streamFormat == QLatin1String("m3u8"));
    connect(m_actHls, &QAction::toggled, this, [this](bool on) { setStreamFormat(on ? QStringLiteral("m3u8") : QStringLiteral("ts")); });
    gearMenu->addSeparator();
    // The audio and subtitle tracks of the current file, filled on open: the lists are empty until the file has loaded.
    m_audioMenu = gearMenu->addMenu(ambient::qicon(QStringLiteral("audio"), 18), QStringLiteral("Audio track"));
    m_subMenu = gearMenu->addMenu(ambient::qicon(QStringLiteral("subtitles"), 18), QStringLiteral("Subtitles"));
    m_gearTrackSep = gearMenu->addSeparator();
    QAction *actPip = gearMenu->addAction(ambient::qicon(QStringLiteral("pip"), 18), QStringLiteral("Picture-in-Picture\tP"));
    connect(actPip, &QAction::triggered, this, [this] { setPipMode(!m_isPip); });
    m_actMulti = gearMenu->addAction(ambient::qicon(QStringLiteral("multiscreen"), 18), QString());
    connect(m_actMulti, &QAction::triggered, this, [this] { setMultiScreen(!m_screens->isDual()); });
    syncMultiAction();
    QAction *actFull = gearMenu->addAction(ambient::qicon(QStringLiteral("fullscreen"), 18), QStringLiteral("Fullscreen\tF"));
    connect(actFull, &QAction::triggered, this, [this] { setFullscreenMode(!m_isFullscreen); });
    QAction *actKeys = gearMenu->addAction(ambient::qicon(QStringLiteral("hotkeys"), 18), QStringLiteral("Keyboard shortcuts"));
    connect(actKeys, &QAction::triggered, this, &MainWindow::showHotkeys);
    connect(gearMenu, &QMenu::aboutToShow, this, &MainWindow::syncGearMenu);
    m_videoContainer->gearBtn->setMenu(gearMenu);
    m_gearMenu = gearMenu;
    connect(m_watchInfo, &WatchInfo::menuClicked, this, [this] {
        QWidget *anchor = m_watchInfo->menuAnchor();
        m_gearMenu->adjustSize();
        const QSize size = m_gearMenu->sizeHint();
        // Above the button, right edges aligned: the panel sits at the bottom of the window.
        m_gearMenu->popup(anchor->mapToGlobal(QPoint(anchor->width() - size.width(), -size.height() - 4)));
    });

    // The Home page owns the persistent sidebar and every content page.
    perf_trace::mark("home_start");
    m_home = new HomePage(updater::currentVersion(), [this](const QString &url, std::function<void(const QPixmap &)> done) { loadCardLogo(url, std::move(done)); });
    perf_trace::mark("home_built");
    m_home->setLivePage(livePage);
    m_home->setRowLogoSource([this](const QString &url) { return cachedRowLogo(url); }, [this](const QString &url) { loadRowLogo(url); });
    wireHome();
    connect(livePage, &QStackedWidget::currentChanged, this, [this] {
        m_home->setLiveGlow(m_liveStack->currentWidget() == m_liveSplit ? ambient::Glow::live() : ambient::Glow::at(50, 8, 1.4));
    });

    // The header sits above everything: the brand, the pages' links, the window's buttons.
    m_titlebar = new TitleBar;
    m_titlebar->setNav(m_home->navBar());
    m_titlebar->setTrailing(m_home->headerTools());
    connect(m_titlebar, &TitleBar::minimizeClicked, this, &QWidget::showMinimized);
    connect(m_titlebar, &TitleBar::maximizeClicked, this, &MainWindow::toggleMaximize);
    connect(m_titlebar, &TitleBar::closeClicked, this, &QWidget::close);
    connect(m_titlebar, &TitleBar::dragRequested, this, &MainWindow::onTitlebarDrag);
    connect(m_titlebar, &TitleBar::doubleClicked, this, &MainWindow::toggleMaximize);

    auto *root = new ambient::RoomBackdrop;
    auto *rootCol = new QVBoxLayout(root);
    rootCol->setContentsMargins(0, 0, 0, 0);
    rootCol->setSpacing(0);
    rootCol->addWidget(m_titlebar);
    m_netBanner = buildNetBanner();
    rootCol->addWidget(m_netBanner);
    rootCol->addWidget(m_home, 1);
    setCentralWidget(root);

    // The window-level notice, "Switched to Cabin" or "Couldn't save...", floats bottom-centre over whatever page is showing. Player notices
    // use the video's own toast instead: see notify.
    m_notice = new Toast(root);
    m_notice->setObjectName(QStringLiteral("WindowNotice"));
    m_notice->setWindowStyle(true);
    m_notice->setBottomOffset(28);

    // Border resize grips float above everything: children of the window itself, not the central widget, so they're never clipped by it.
    const struct {
        const char *key;
        Qt::Edges edges;
        Qt::CursorShape cursor;
    } grips[] = {
        {"top", Qt::TopEdge, Qt::SizeVerCursor},
        {"bottom", Qt::BottomEdge, Qt::SizeVerCursor},
        {"left", Qt::LeftEdge, Qt::SizeHorCursor},
        {"right", Qt::RightEdge, Qt::SizeHorCursor},
        {"topleft", Qt::TopEdge | Qt::LeftEdge, Qt::SizeFDiagCursor},
        {"topright", Qt::TopEdge | Qt::RightEdge, Qt::SizeBDiagCursor},
        {"bottomleft", Qt::BottomEdge | Qt::LeftEdge, Qt::SizeBDiagCursor},
        {"bottomright", Qt::BottomEdge | Qt::RightEdge, Qt::SizeFDiagCursor},
    };
    for (const auto &grip : grips)
        m_edgeGrips.insert(QString::fromLatin1(grip.key), new WindowGrip(this, grip.edges, grip.cursor, this));
    connect(motion::frameClock(), &motion::FrameClock::scrolling, this, &MainWindow::onScrolling);
    layoutEdgeGrips();

    refreshHome();
    updateTitle();
}

QFrame *MainWindow::buildNetBanner()
{
    // The full-width "provider unreachable" strip under the title bar. Hidden by default; shown when a category or channel fetch fails, the
    // empty-app case, and hidden again on any successful load.
    // The design's alert: a red-tinted pill in the page's gutter, its mark, the message, Retry.
    auto *banner = new QFrame;
    banner->setObjectName(QStringLiteral("NetBanner"));
    auto *outer = new QHBoxLayout(banner);
    outer->setContentsMargins(56, 4, 56, 12);
    auto *pill = new QFrame;
    pill->setObjectName(QStringLiteral("NetBannerPill"));
    pill->setFixedHeight(48);
    outer->addWidget(pill);
    auto *row = new QHBoxLayout(pill);
    row->setContentsMargins(16, 0, 6, 0);
    row->setSpacing(10);
    auto *mark = new QLabel;
    mark->setObjectName(QStringLiteral("NetBannerMark"));
    mark->setPixmap(ambient::icon(QStringLiteral("unreachable"), 18, devicePixelRatioF(), QColor(0xFF, 0x6B, 0x7C)));
    m_netBannerText = new QLabel;
    m_netBannerText->setObjectName(QStringLiteral("NetBannerText"));
    m_netBannerText->setFont(theme::font(13.5));
    auto *retry = new ambient::FacePushButton(QStringLiteral("Retry"));
    retry->setObjectName(QStringLiteral("NetBannerRetry"));
    retry->setFace(36);
    retry->setLabelSize(13, 18);
    retry->setIconKind(QStringLiteral("reload"));
    retry->setFixedSize(retry->sizeHint());
    connect(retry, &QPushButton::clicked, this, &MainWindow::retryAfterNetError);
    auto *close = new QPushButton;
    close->setObjectName(QStringLiteral("NetBannerClose"));
    close->setIcon(icons::winIcon(QStringLiteral("close"), theme::TEXT_DIM, 12));
    close->setIconSize(QSize(12, 12));
    close->setFixedSize(28, 28);
    close->setToolTip(QStringLiteral("Dismiss"));
    close->setCursor(Qt::PointingHandCursor);
    connect(close, &QPushButton::clicked, this, &MainWindow::hideNetBanner);
    row->addWidget(mark);
    row->addWidget(m_netBannerText, 1);
    row->addWidget(retry);
    row->addWidget(close);
    banner->hide();
    return banner;
}

void MainWindow::showNetBanner(const QString &message)
{
    m_netErrorActive = true;
    m_netBannerText->setText(message);
    // Never over the video in fullscreen or PiP; it reappears on exit if unresolved.
    m_netBanner->setVisible(!m_isFullscreen && !m_isPip);
}

void MainWindow::hideNetBanner()
{
    m_netErrorActive = false;
    m_netBanner->hide();
}

void MainWindow::retryAfterNetError()
{
    hideNetBanner();
    loadCategories();  // it cascades: categories, then restore or select, then channels
}

void MainWindow::wireHome()
{
    connect(m_home, &HomePage::profileChosen, this, &MainWindow::onHomeProfileChosen);
    connect(m_home, &HomePage::addProfileRequested, this, &MainWindow::addProfile);
    connect(m_home, &HomePage::editProfileRequested, this, &MainWindow::editProfile);
    connect(m_home, &HomePage::removeProfileRequested, this, &MainWindow::removeCurrentProfile);
    connect(m_home, &HomePage::deleteProfileRequested, this, &MainWindow::deleteProfile);
    connect(m_home, &HomePage::continueRequested, this, &MainWindow::onHomeContinue);
    connect(m_home, &HomePage::liveTvRequested, this, &MainWindow::onLiveTvNav);
    connect(m_home, &HomePage::homeRequested, this, &MainWindow::onHomeNav);
    connect(m_home, &HomePage::channelChosen, this, &MainWindow::onHomeChannelChosen);
    connect(m_home, &HomePage::categoryOpened, this, &MainWindow::onSearchCategory);
    connect(m_home, &HomePage::searchIndexRequested, this, &MainWindow::loadSearchIndex);
    connect(m_home, &HomePage::guideRequested, this, &MainWindow::loadGuide);
    connect(m_home, &HomePage::guideEpgRequested, this, &MainWindow::fetchGuideEpg);
    connect(m_home, &HomePage::favoriteToggled, this, &MainWindow::toggleFeaturedFavorite);
    connect(m_home, &HomePage::formatChanged, this, &MainWindow::setStreamFormat);
    connect(m_home, &HomePage::lowLatencyChanged, this, &MainWindow::onSettingsLowLatency);
    connect(m_home, &HomePage::checkUpdatesRequested, this, [this] { checkForUpdates(false); });
    connect(m_home, &HomePage::accountRequested, this, &MainWindow::showAccount);
    connect(m_home, &HomePage::hotkeysRequested, this, &MainWindow::showHotkeys);
}

void MainWindow::wireController()
{
    connect(m_controller, &PlayerController::stateChanged, this, &MainWindow::onControllerState);
    connect(m_controller, &PlayerController::hwdecOk, this, &MainWindow::onHwdecOk);
    connect(m_controller, &PlayerController::volumeGlided, this, &MainWindow::queueConfigSave);  // saved once it settles
    connect(m_controller, &PlayerController::hwdecWarning, this, &MainWindow::onHwdecWarning);
    connect(m_controller, &PlayerController::streamUnhealthy, this, &MainWindow::onStreamUnhealthy);
    connect(m_controller, &PlayerController::playbackStarted, this, [] { perf_trace::mark("first_frame"); });
    // Preferences the OSD changes directly on the controller: persist them.
    OsdBar *osd = m_videoContainer->osd;
    connect(osd, &OsdBar::playerChanged, this, &MainWindow::queueConfigSave);
}

// -------------------------------------------------------------------------------------- Home --- //
void MainWindow::refreshHome()
{
    m_home->setProfiles(m_profiles, profileName());
    m_home->setActiveMeta(m_categories.isEmpty() ? std::nullopt : std::optional<int>(static_cast<int>(m_categories.size())));

    // The hero: what's playing now, else the last channel watched.
    std::optional<Stream> featured = m_controller->currentStream();
    if (!featured && !m_recent.isEmpty())
        featured = m_recent.first();
    m_featuredStream = featured;
    if (!featured) {
        m_home->setContinue({}, {});
    } else {
        // The programme comes from EPG; until then show the channel's category, never the resolution.
        const QString category = textfmt::cleanName(featured->category);
        m_home->setContinue(featured->name, category.isEmpty() ? QStringLiteral("Live now") : category, featured->num);
        if (!featured->icon.isEmpty())
            m_home->setContinueLogo(featured->icon);
        fetchHeroEpg(*featured);
    }
    pushHomeStats();

    const QList<std::pair<Stream, QString>> rows = recentRows();
    m_home->setRecent(rows);
    m_home->setFavorites(m_favorites);
    QSet<qint64> onHome;
    for (const auto &[stream, when] : rows)
        onHome.insert(stream.id);
    const auto [label, picks] = homeSample(onHome);
    m_home->setTrending(label, picks);
    m_home->setFormat(m_streamFormat);
    m_home->setLowLatency(m_config->player.lowLatency);
    m_home->setDecoder(m_decoderText, m_decoderHw);
    updateAccountCard();
    if (m_titlebar)
        m_titlebar->setProfile(profileName());
}

void MainWindow::updateAccountCard()
{
    const QJsonObject info = m_userInfo.value_or(QJsonObject());
    const auto text = [&info](const char *key) { return info.contains(QLatin1String(key)) ? jsonutil::str(info[QLatin1String(key)]) : QString(); };
    m_home->setAccount(profileName(), text("status"), info.isEmpty() ? QString() : formatExpiry(info[QLatin1String("exp_date")]), text("active_cons"), text("max_connections"),
                       info.isEmpty() ? std::nullopt : expiry::daysLeft(info[QLatin1String("exp_date")]));
}

// Once a start, as soon as the account's answer is in: a subscription that ends within three weeks, or already has, says so and when.
void MainWindow::warnIfExpiringSoon()
{
    if (m_expiryChecked || !m_userInfo || m_userInfo->isEmpty())
        return;
    m_expiryChecked = true;
    const std::optional<qint64> when = expiry::timestamp((*m_userInfo)[QLatin1String("exp_date")]);
    if (!when)
        return;  // never ends
    const QDateTime now = appclock::nowLocal();
    const std::optional<expiry::Warning> warning = expiry::startWarning(cleanOr(profileName()), *when, now);
    if (!warning)
        return;
    qCInfo(lcMain).noquote() << QStringLiteral("Subscription ends in %1 day(s): warned at start.").arg(expiry::daysLeft(*when, now));
    // After the start has finished its own work: the channel tunes behind the message.
    QTimer::singleShot(0, this, [this, w = *warning] { dialogs::message(this, w.title, w.text, QStringLiteral("warning")); });
}

// The label and channels for Home's "From {category}" shelf: the first channels of the list Live TV shows, in provider order, so the copy says
// where they come from, never "trending". Channels Home already has a tile for are left out, and when that list is the Favorites pseudo-category
// there's no shelf at all. Stops after HOME_SAMPLE picks, so a 15k list costs a handful of iterations.
std::pair<QString, QList<Stream>> MainWindow::homeSample(const QSet<qint64> &onHome) const
{
    const QListWidgetItem *current = m_listCat->currentItem();
    const CategoryId id = currentCategoryId();
    if (!current || (id && isPseudoCat(*id)) || m_channels.isEmpty())
        return {};
    QList<Stream> picks;
    for (const Stream &stream : m_channels) {
        if (!m_favIds.contains(stream.id) && !onHome.contains(stream.id)) {
            picks.append(stream);
            if (picks.size() >= HOME_SAMPLE)
                break;
        }
    }
    static const QRegularExpression countSuffix(QStringLiteral("\\s*\\(\\s*[\\d,.]+\\s*\\)\\s*$"));  // "Favorites (5)" is "Favorites"
    QString label;
    if (id) {
        label = current->text();
        label.remove(countSuffix);
    }
    return {label, picks};
}

QList<std::pair<Stream, QString>> MainWindow::recentRows() const
{
    // "Continue watching": the live history, newest first, as (stream, "5m ago").
    QList<std::pair<Stream, QString>> rows;
    for (qsizetype i = 0; i < qMin<qsizetype>(m_recent.size(), config::kRecentLimit); ++i)
        rows.append(std::make_pair(m_recent.at(i), relativeTime(m_recentWhen.value(m_recent.at(i).id, 0))));
    return rows;
}

void MainWindow::onHomeNav()
{
    // The sidebar's Home: the dashboard may be stale.
    refreshHome();
    loadSearchIndex();
}

void MainWindow::onSettingsLowLatency(bool on)
{
    m_controller->setLowLatency(on);
    m_videoContainer->osd->syncFromController();
    m_watchInfo->syncPlayer();
    queueConfigSave();
}

void MainWindow::toggleFeaturedFavorite()
{
    if (m_featuredStream) {
        toggleFavorite(*m_featuredStream);
        m_home->setFavorites(m_favorites);  // refresh the home row
    }
}

void MainWindow::showHome()
{
    if (m_isFullscreen)
        setFullscreenMode(false);
    if (m_isPip)
        setPipMode(false);
    refreshHome();
    loadSearchIndex();  // populates the Channels stat, and powers search
    m_home->showDashboard();
}

void MainWindow::showPlayer()
{
    // Live TV's split view, channels and video: where playback lives.
    m_liveStack->setCurrentWidget(m_liveSplit);
    m_home->showLive();
    m_videoContainer->setFocus();
}

void MainWindow::showCategories()
{
    // Live TV's landing page: the full-page category grid. A channel keeps playing meanwhile, and its tile shows it.
    if (m_isFullscreen || m_isPip)
        return;  // the video owns the page then
    m_liveStack->setCurrentWidget(m_catGrid);
    m_home->showLive();
    m_catGrid->scrollToCategory(currentCategoryId());
    m_catGrid->focusTiles();
}

void MainWindow::syncLiveChrome()
{
    // Fullscreen and PiP give the whole page to the video: no channel pane, no info under it, and never the category grid.
    const bool immersive = m_isFullscreen || m_isPip;
    // Two screens side by side each carry their own controls over the picture, so the info under the video makes way for them.
    const bool dual = m_screens->isDual();
    m_leftPanel->setVisible(!immersive);
    m_watchCol->setImmersive(immersive || dual);
    m_screens->setImmersive(immersive);
    // Two pictures side by side are as big as the window is wide, so they run from edge to edge and the channels move under them.
    const bool stacked = dual && !immersive;
    m_rootLayout->setDirection(stacked ? QBoxLayout::TopToBottom : QBoxLayout::LeftToRight);
    m_rootLayout->setStretch(1, stacked ? 1 : 0);
    m_rootLayout->setContentsMargins(immersive || stacked ? QMargins() : SPLIT_MARGINS);
    m_rootLayout->setSpacing(immersive || stacked ? 0 : SPLIT_GAP);
    m_leftPanel->layout()->setContentsMargins(stacked ? DUAL_PANE_MARGINS : QMargins());
    m_paneHeader->setDirection(stacked ? QBoxLayout::LeftToRight : QBoxLayout::TopToBottom);
    m_paneHeader->setSpacing(stacked ? 22 : 0);
    m_paneHeader->setAlignment(m_backBtn, stacked ? Qt::AlignVCenter : Qt::AlignLeft);
    m_catBtn->setVisible(!stacked);  // no room on one line: the rows name their category too
    m_multiClose->setVisible(stacked);
    fitLiveSplit();
    m_videoContainer->setControlsBelow(!immersive && !dual);
    if (!immersive && !dual)
        m_watchInfo->syncPlayer();
    if (immersive)
        m_liveStack->setCurrentWidget(m_liveSplit);
}

void MainWindow::fitLiveSplit()
{
    if (m_screens->isDual() && !m_isFullscreen && !m_isPip) {
        const QSize room = m_liveSplit->size();
        m_watchCol->setFixedHeight(qMax(120, qMin(MultiScreen::heightFor(room.width()), room.height() - DUAL_PANE_MIN)));
        m_leftPanel->setMinimumWidth(0);
        m_leftPanel->setMaximumWidth(QWIDGETSIZE_MAX);
        return;
    }
    m_watchCol->setMinimumHeight(0);
    m_watchCol->setMaximumHeight(QWIDGETSIZE_MAX);
    // The channel pane: about a third of the window, 624 px at 1920, never under 400.
    m_leftPanel->setFixedWidth(qBound(400, static_cast<int>(width() * 0.325), 624));
}

void MainWindow::onHomeProfileChosen(const config::Profile &profile)
{
    if (m_activeProfile && profile.name == m_activeProfile->name) {
        showPlayer();
        return;
    }
    switchProfile(profile, [this] { showPlayer(); });
}

void MainWindow::onHomeContinue()
{
    // Resume: keep whatever's playing, else replay the hero's channel, the last one watched.
    if (!m_controller->currentStream()) {
        if (m_featuredStream || !m_recent.isEmpty()) {
            onHomeChannelChosen(m_featuredStream ? *m_featuredStream : m_recent.first());
            return;
        }
    }
    showPlayer();
}

void MainWindow::onHomeChannelChosen(const Stream &stream)
{
    // Quick launch from the dashboard: recent, favorite or search. It goes to the selected screen, like a click in the list.
    if (m_screens->selected() == 1)
        playSecond(stream);
    else
        playStream(stream);
    if (const std::optional<int> row = rowForStreamId(stream.id))
        m_listChan->setCurrentRow(*row);
    showPlayer();
}

void MainWindow::onSearchCategory(const Category &category)
{
    // Open a category, picked in Search, in the Live TV browser.
    for (int row = 0; row < m_listCat->count(); ++row) {
        if (m_listCat->item(row)->data(kRoleId).toString() == category.id) {
            m_listCat->setCurrentRow(row);
            break;
        }
    }
    showPlayer();
}

void MainWindow::pushHomeStats()
{
    m_home->setStats(m_searchIndex ? std::optional<int>(static_cast<int>(m_searchIndex->size())) : std::nullopt,
                     m_categories.isEmpty() ? std::nullopt : std::optional<int>(static_cast<int>(m_categories.size())), static_cast<int>(m_favorites.size()), static_cast<int>(m_recent.size()));
}

void MainWindow::loadGuide()
{
    // The Guide lists the full lineup, the search index, not whatever Live TV category happened to be open. Until the index arrives it shows the
    // loaded category, and onSearchIndex feeds it again.
    QList<Stream> channels;
    if (m_searchIndex) {
        m_guideWaiting = false;
        channels = *m_searchIndex;
    } else {
        m_guideWaiting = true;
        channels = m_channels;
        loadSearchIndex();
    }
    m_home->setGuideChannels(channels.mid(0, GUIDE_LIMIT));
    m_home->setGuideCurrent(playingLiveId());
}

void MainWindow::fetchGuideEpg(qint64 streamId)
{
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    const int gen = m_profileGen;
    const auto deliver = [this, streamId, gen](const QList<Programme> &programmes) {
        if (gen == m_profileGen)
            m_home->setGuideProgrammes(streamId, programmes);
    };
    workers::runAsync(this, [client, streamId] { return client->getSimpleDataTable(streamId); }, deliver, [deliver](const std::exception_ptr &) { deliver({}); });
}

void MainWindow::onLiveTvNav()
{
    // The sidebar's Live TV: the split view while a channel plays, else the category grid.
    if (playingLiveId())
        showPlayer();
    else
        showCategories();
}

void MainWindow::fetchHeroEpg(const Stream &stream)
{
    // A best-effort now and next for the dashboard hero: read-only EPG metadata that never opens a stream, so it's safe alongside the one connection.
    const qint64 id = stream.id;
    const int gen = m_profileGen;
    m_heroEpgTarget = id;
    // Every Home visit refreshes the hero: reuse a recent answer for the same channel instead of asking the provider again each time.
    if (m_heroMemoId == id && m_heroMemoGen == gen && monotonic() - m_heroMemoAt < HERO_EPG_TTL_S) {
        onHeroEpg(id, m_heroMemo);
        return;
    }
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    workers::runAsync(
        this, [client, id] { return client->getShortEpg(id, 3); },
        [this, id, gen](const QJsonArray &listings) {
            if (gen != m_profileGen)
                return;  // the old account's answer
            m_heroMemoId = id;
            m_heroMemoGen = gen;
            m_heroMemoAt = monotonic();
            m_heroMemo = listings;
            onHeroEpg(id, listings);
        },
        [](const std::exception_ptr &) {});
}

void MainWindow::onHeroEpg(qint64 id, const QJsonArray &listings)
{
    if (m_heroEpgTarget != id)
        return;  // a newer hero superseded this fetch
    const NowNext parsed = parseNowNext(listings);
    if (!parsed.now.isEmpty() || !parsed.next.isEmpty())
        m_home->setNowNext(parsed.now, parsed.next, parsed.fraction, parsed.start, parsed.stop);
}

// ------------------------------------------------------------------------- history and saving --- //
void MainWindow::loadRecent(const QString &name)
{
    // The live history. A malformed row, from a hand edit, a sync conflict or an old format, is skipped: it must never stop the app from starting.
    m_recent.clear();
    m_recentWhen.clear();
    const QJsonArray rows = config::loadRecent(name);
    for (const QJsonValue &value : rows) {
        const std::optional<Stream> stream = dictToStream(value);
        if (!stream || stream->kind != QLatin1String("live") || m_recentWhen.contains(stream->id))
            continue;
        const QJsonValue watched = value.toObject()[QLatin1String("watched_at")];
        const std::optional<qint64> when = jsonutil::truthy(watched) ? jsonutil::toInt(watched) : std::optional<qint64>(0);
        m_recent.append(*stream);
        m_recentWhen.insert(stream->id, when.value_or(0));
    }
}

QList<Stream> MainWindow::loadFavoriteStreams(const QString &name) const
{
    // Favorites as Streams: live channels only, as a VOD row saved by an older build would replay as a bogus /live/ URL. Bad rows are skipped.
    QList<Stream> out;
    QSet<qint64> seen;
    const QJsonArray rows = config::loadFavorites(name);
    for (const QJsonValue &value : rows) {
        const std::optional<Stream> stream = dictToStream(value);
        if (stream && stream->kind == QLatin1String("live") && !seen.contains(stream->id)) {
            seen.insert(stream->id);
            out.append(*stream);
        }
    }
    return out;
}

void MainWindow::recordRecent(const Stream &stream)
{
    m_recent.removeIf([&stream](const Stream &s) { return s.id == stream.id; });
    m_recent.prepend(stream);
    m_recent = m_recent.mid(0, config::kRecentLimit);
    m_recentWhen.insert(stream.id, appclock::nowSecs());
    syncRailPins();
    // Debounced: zapping through 20 channels is one write, not 20.
    m_recentProfile = profileName();
    m_recentSaveTimer.start();
}

void MainWindow::flushRecent()
{
    // Writes the pending history change now: the debounce's target, and before a profile switch or rename and on exit.
    m_recentSaveTimer.stop();
    if (!m_recentProfile)
        return;
    const QString profile = *std::exchange(m_recentProfile, std::nullopt);
    if (!config::saveRecent(profile, recentDicts()))
        warnSaveFailed();
}

void MainWindow::queueConfigSave()
{
    m_configSaveTimer.start();
}

void MainWindow::flushConfig()
{
    m_configSaveTimer.stop();
    if (!config::saveConfig(*m_config))
        warnSaveFailed();
}

void MainWindow::warnSaveFailed()
{
    // Once per session: a settings or history write failed, and it's already logged.
    if (m_saveWarned || m_closing)
        return;
    m_saveWarned = true;
    notify(QStringLiteral("Couldn't save settings — check that %APPDATA%\\IPTVPlayer is writable."), 8000, QStringLiteral("warning"));
}

QJsonArray MainWindow::recentDicts() const
{
    QJsonArray out;
    for (const Stream &stream : m_recent) {
        QJsonObject row = streamToDict(stream);
        row.insert(QLatin1String("watched_at"), m_recentWhen.value(stream.id, 0));
        out.append(row);
    }
    return out;
}

// ------------------------------------------------------------------------------------- logos --- //
// Fetches and caches a logo or backdrop for the dashboard and the now-playing card; the callback runs on success only. Decoded and downscaled
// off the GUI thread on the image pool, and concurrent requests for the same URL share one fetch. A priority above 0, art the user is looking at
// right now, jumps the queue: a fetch of the same URL that's already queued is moved up with it.
void MainWindow::loadCardLogo(const QString &url, std::function<void(const QPixmap &)> callback, int priority)
{
    if (url.isEmpty())
        return;
    const auto cached = m_homeLogoIndex.constFind(url);
    if (cached != m_homeLogoIndex.constEnd()) {
        m_homeLogoList.splice(m_homeLogoList.end(), m_homeLogoList, cached.value());
        callback(cached.value()->second);
        return;
    }
    const double now = monotonic();
    const auto pending = m_cardLogoWaiters.constFind(url);
    if (pending != m_cardLogoWaiters.constEnd() && now - pending.value()->started < FETCH_STALE_S) {
        pending.value()->callbacks.append(std::move(callback));
        if (priority)
            workers::promote(pending.value()->job, priority);
        return;
    }
    auto mine = std::make_shared<CardWaiter>();
    mine->started = now;
    mine->callbacks.append(std::move(callback));
    m_cardLogoWaiters.insert(url, mine);
    const int epoch = m_epgEpoch;  // bumps on a profile switch
    const std::shared_ptr<xtream::HttpSession> session = m_iconSession;
    // Only drop the entry this fetch created: after a profile switch a newer request for the same URL may own the slot.
    const auto release = [this, url, mine] {
        const bool own = m_cardLogoWaiters.value(url) == mine;
        if (own)
            m_cardLogoWaiters.remove(url);
        return own;
    };
    mine->job = workers::runAsync(
        this, [url, session] { return fetchImage(url, session, CARD_LOGO_EDGE); },
        [this, url, mine, epoch, release](const QImage &image) {
            const bool own = release();
            if (epoch != m_epgEpoch || image.isNull())
                return;
            const QPixmap pixmap = QPixmap::fromImage(image);
            cacheCardLogo(url, pixmap);
            if (own)
                for (const auto &callbackFn : std::as_const(mine->callbacks))
                    callbackFn(pixmap);
        },
        [release](const std::exception_ptr &) { release(); }, workers::Pool::Image, priority);
}

void MainWindow::cacheCardLogo(const QString &url, const QPixmap &pixmap)
{
    // An LRU insert bounded by decoded size.
    const auto bytesOf = [](const QPixmap &p) { return static_cast<qint64>(p.width()) * p.height() * 4; };
    const auto old = m_homeLogoIndex.constFind(url);
    if (old != m_homeLogoIndex.constEnd())
        m_homeLogoBytes -= bytesOf(old.value()->second);
    lruInsert(m_homeLogoList, m_homeLogoIndex, url, pixmap);
    m_homeLogoBytes += bytesOf(pixmap);
    while (m_homeLogoBytes > CARD_CACHE_BYTES && m_homeLogoList.size() > 1) {
        m_homeLogoBytes -= bytesOf(m_homeLogoList.front().second);
        m_homeLogoIndex.remove(m_homeLogoList.front().first);
        m_homeLogoList.pop_front();
    }
}

QPixmap MainWindow::rowLogo(int row)
{
    const Stream *stream = streamAtRow(row);
    return stream ? cachedRowLogo(stream->icon) : QPixmap();
}

QPixmap MainWindow::cachedRowLogo(const QString &url)
{
    if (url.isEmpty())
        return {};
    const auto found = m_iconIndex.constFind(url);
    if (found == m_iconIndex.constEnd())
        return {};
    m_iconList.splice(m_iconList.end(), m_iconList, found.value());
    return found.value()->second;
}

void MainWindow::loadRowLogo(const QString &url)
{
    // Fetches one row logo on the image pool, decoded and downscaled off the GUI thread. Failed URLs aren't retried this session; a marker older than
    // FETCH_STALE_S is presumed lost and may be retried.
    if (url.isEmpty() || m_iconFailed.contains(url) || m_iconIndex.contains(url))
        return;
    const double now = monotonic();
    const auto started = m_iconFetching.constFind(url);
    if (started != m_iconFetching.constEnd() && now - started.value() < FETCH_STALE_S)
        return;
    m_iconFetching.insert(url, now);
    const int epoch = m_epgEpoch;  // bumps on a profile switch
    const std::shared_ptr<xtream::HttpSession> session = m_iconSession;
    workers::runAsync(
        this, [url, session] { return fetchImage(url, session, kRowLogo * 2); },  // enough source pixels for a crisp tile at 200%
        [this, url, epoch](const QImage &image) { onRowLogo(url, epoch, image); }, [this, url, epoch](const std::exception_ptr &) { onRowLogo(url, epoch, QImage()); }, workers::Pool::Image);
}

void MainWindow::onRowLogo(const QString &url, int epoch, const QImage &image)
{
    m_iconFetching.remove(url);
    if (epoch != m_epgEpoch)
        return;
    if (image.isNull()) {
        m_iconFailed.insert(url);
        return;
    }
    lruInsert(m_iconList, m_iconIndex, url, QPixmap::fromImage(image));
    while (static_cast<int>(m_iconList.size()) > ICON_CACHE_MAX) {
        m_iconIndex.remove(m_iconList.front().first);
        m_iconList.pop_front();
    }
    m_listChan->viewport()->update();
    m_home->rowLogoArrived(url);
}

// ------------------------------------------------------------- the channel index and the cache --- //
void MainWindow::loadSearchIndex()
{
    if (m_searchIndex) {
        m_home->setSearchIndex(*m_searchIndex);
        return;
    }
    if (m_searchIndexGen == m_profileGen)
        return;  // already on its way for this profile
    m_searchIndexGen = m_profileGen;
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    cachedFetch(
        QStringLiteral("live|all"), [client] { return client->getStreams(); }, [this](const QList<Stream> &streams) { onSearchIndex(streams); },
        [this](const std::exception_ptr &) { m_searchIndexGen.reset(); },  // let the next Home or Search visit retry
        CACHE_TTL_LIVE_S);
}

void MainWindow::onSearchIndex(const QList<Stream> &streams)
{
    m_searchIndex = streams;
    m_home->setSearchIndex(streams);
    QHash<QString, int> counts;
    for (const Stream &stream : streams)
        if (!stream.categoryId.isEmpty())
            counts[stream.categoryId] += 1;
    m_catGrid->setCounts(counts, static_cast<int>(streams.size()));
    pushHomeStats();
    if (m_guideWaiting)
        loadGuide();  // the Guide opened before the full lineup was known
}

// runAsync through the session cache. A fresh cached answer is delivered synchronously; otherwise the answer is cached on success. Both callbacks
// are dropped if the profile changed while the request was in flight, so the old account's data never lands.
void MainWindow::cachedFetch(const QString &key, std::function<QList<Stream>()> fetch, std::function<void(const QList<Stream> &)> onResult, std::function<void(const std::exception_ptr &)> onError, double ttl)
{
    for (auto it = m_catalogCache->begin(); it != m_catalogCache->end(); ++it) {
        if (it->first == key) {
            if (monotonic() - it->second.at < ttl) {
                m_catalogCache->splice(m_catalogCache->end(), *m_catalogCache, it);
                onResult(m_catalogCache->back().second.data);
                return;
            }
            break;
        }
    }
    const int gen = m_profileGen;
    workers::runAsync(
        this, std::move(fetch),
        [this, gen, key, onResult = std::move(onResult)](const QList<Stream> &streams) {
            if (gen != m_profileGen)
                return;
            m_catalogCache->remove_if([&key](const auto &entry) { return entry.first == key; });
            m_catalogCache->emplace_back(key, CatalogEntry{monotonic(), streams});
            while (static_cast<int>(m_catalogCache->size()) > CACHE_MAX_ENTRIES)
                m_catalogCache->pop_front();
            onResult(streams);
        },
        [this, gen, onError = std::move(onError)](const std::exception_ptr &error) {
            if (gen == m_profileGen && onError)
                onError(error);
        });
}

QString MainWindow::errorText(const std::exception_ptr &error)
{
    // One user-facing line for a provider failure, never credentials.
    const auto [headline, detail] = xtream::errorSummary(error);
    return detail.isEmpty() ? headline : headline + QStringLiteral(" — ") + detail;
}

// ------------------------------------------------------------------------------- now playing --- //
void MainWindow::fetchNowPlaying(const Stream &stream)
{
    // Feeds the player's now-playing overlay, logo and current programme: both read-only, as the logo is cached and EPG is metadata, no stream.
    const qint64 id = stream.id;
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    m_nowPlayingTarget = id;
    if (!stream.icon.isEmpty()) {
        // It only lands if that channel is still what's playing: a slow fetch from a channel zapped past must not overwrite the current card's logo.
        loadCardLogo(
            stream.icon,
            [this, id](const QPixmap &pixmap) {
                const std::optional<Stream> &current = m_controller->currentStream();
                if (current && current->id == id) {
                    m_videoContainer->nowPlaying->setLogo(pixmap);
                    m_videoContainer->channelLabel->setLogo(pixmap);
                    m_watchInfo->setLogo(pixmap);
                }
            },
            ART_PRIORITY);
    }
    workers::runAsync(this, [client, id] { return client->getShortEpg(id, 4); }, [this, id](const QJsonArray &listings) { onNowPlayingEpg(id, listings); }, [](const std::exception_ptr &) {});
}

void MainWindow::previewWatchingForTests(int row)
{
    if (row < 0 || row >= m_channels.size())
        return;
    const Stream stream = m_channels.at(row);
    m_previewId = stream.id;
    syncWatchInfo(stream);
    m_listChan->viewport()->update();
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    const qint64 id = stream.id;
    workers::runAsync(
        this, [client, id] { return client->getShortEpg(id, 4); },
        [this, id](const QJsonArray &listings) {
            if (m_previewId == id)
                m_watchInfo->setListings(listings);
        },
        [](const std::exception_ptr &) {});
}

void MainWindow::previewFullscreenForTests(int row)
{
    // What setFullscreenMode lays out, minus showFullScreen, with the overlays filled in as if the row played: a hidden test run can
    // photograph them.
    if (row < 0 || row >= m_channels.size())
        return;
    previewWatchingForTests(row);
    const Stream stream = m_channels.at(row);
    m_isFullscreen = true;
    m_titlebar->setVisible(false);
    m_home->setChromeVisible(false);
    syncLiveChrome();
    m_videoContainer->setFullscreen(true);
    m_videoContainer->setIdle(false);
    const QPixmap logo = cachedRowLogo(stream.icon);
    const auto [a, b] = ambient::channelPair(cleanOr(stream.name), logo);
    m_videoContainer->setStandInForTests(a, b);
    m_videoContainer->nowPlaying->setChannel(cleanOr(stream.name), logo, stream.num);
    m_videoContainer->channelLabel->setChannel(cleanOr(stream.name), stream.num);
    m_videoContainer->channelLabel->setLogo(logo);
    m_videoContainer->nowPlaying->setProgram(QStringLiteral("Grand Prix Qualifying — Live"), QStringLiteral("11:00"), QStringLiteral("12:45"), 0.42);
    m_videoContainer->osd->setChannelName(cleanOr(stream.name));
    m_videoContainer->osd->updateLiveStats(std::pair<qint64, qint64>(3840, 2160), 4.0);
    m_videoContainer->osd->setBuffer(0.84);
    m_videoContainer->badges->setVideo(std::pair<qint64, qint64>(3840, 2160), 50.0, true);
    m_videoContainer->showOsd();
    m_videoContainer->toast->flash(QStringLiteral("Switched to %1").arg(cleanOr(stream.name)), 60000, QStringLiteral("check"));
}

void MainWindow::previewPipForTests(const QSize &size)
{
    // setPipMode's layout without its window flags, show or move to the screen's corner: a hidden run photographs the small window.
    m_isFullscreen = false;
    m_videoContainer->setFullscreen(false);
    m_isPip = true;
    m_titlebar->setVisible(false);
    m_netBanner->setVisible(false);
    m_home->setChromeVisible(false);
    syncLiveChrome();
    m_videoContainer->setPip(true);
    setMinimumSize(PIP_MIN_WINDOW);
    resize(size);
    m_videoContainer->showOsd();
}

void MainWindow::previewVideoStateForTests(const QString &state)
{
    VideoContainer *video = m_videoContainer;
    video->reconnect->hideOverlay();
    video->clearStatus();
    video->toast->hide();
    video->setIdle(state == QLatin1String("idle"));
    // A hidden window shows no video: the design's picture stands in, dark behind the idle and failed states.
    const bool dark = state == QLatin1String("idle") || state == QLatin1String("failed");
    const QColor a = ambient::room().a();
    const QColor b = ambient::room().b();
    video->setStandInForTests(dark ? QColor() : a, b);
    const QString name = m_channels.isEmpty() ? QStringLiteral("Channel") : cleanOr(m_channels.at(qMin<qsizetype>(1, m_channels.size() - 1)).name);
    if (state == QLatin1String("opening"))
        video->showStatus(QStringLiteral("Tuning in to %1…").arg(name));
    else if (state == QLatin1String("reconnecting"))
        video->reconnect->showReconnecting(2);
    else if (state == QLatin1String("failed"))
        video->reconnect->showFailed(QStringLiteral("Channel unavailable"), QStringLiteral("%1 isn’t responding.").arg(name), QStringLiteral("Watch %1 backup").arg(name), [] {},
                                     QStringLiteral("play"));
}

void MainWindow::previewPageStateForTests(const QString &state)
{
    hideNetBanner();
    m_notice->hide();
    setChannelState(QString());
    if (state == QLatin1String("banner"))
        showNetBanner(QStringLiteral("Connection limit reached"));
    else if (state == QLatin1String("notice"))
        m_notice->flash(QStringLiteral("Couldn't save settings — check that %APPDATA%\\IPTVPlayer is writable."), 60000, QStringLiteral("warning"));
    else if (!state.isEmpty())
        setChannelState(state);
}

void MainWindow::onNowPlayingEpg(qint64 id, const QJsonArray &listings)
{
    if (m_nowPlayingTarget != id)
        return;
    const std::optional<Stream> &current = m_controller->currentStream();
    if (!current || current->id != id)
        return;
    const NowProgramme programme = nowProgramme(listings);
    m_videoContainer->nowPlaying->setProgram(programme.title, programme.start, programme.end, programme.fraction);
    if (current->kind == QLatin1String("live"))
        m_watchInfo->setListings(listings);
}

void MainWindow::onPlayingChanged(const Stream &stream)
{
    // Moves the list cursor to the channel now on air, wherever playback was started from, and repaints the playing marker.
    const bool live = stream.kind == QLatin1String("live");
    if (live) {
        const std::optional<int> row = rowForStreamId(stream.id);
        if (row && *row != m_listChan->currentRow())
            m_listChan->setCurrentRow(*row);
    }
    m_listChan->viewport()->update();
    syncWatchInfo(stream);
    m_catGrid->setPlayingCategory(live ? (stream.categoryId.isEmpty() ? CategoryId() : CategoryId(stream.categoryId)) : CategoryId(QStringLiteral("__none__")));
    m_home->setGuideCurrent(live ? std::optional<qint64>(stream.id) : std::nullopt);
}

void MainWindow::syncWatchInfo(const Stream &stream)
{
    // Points the info under the video at the playing live channel. A re-emit for the same channel, a retry, keeps its programme data.
    const bool live = stream.kind == QLatin1String("live");
    const std::optional<qint64> id = live ? std::optional<qint64>(stream.id) : std::nullopt;
    if (id == m_watchSid) {
        if (live)
            m_watchInfo->setFavorite(m_favIds.contains(stream.id));
        return;
    }
    m_watchSid = id;
    if (!live) {
        m_watchInfo->setChannel({});
        syncNeighbours();
        return;
    }
    QStringList parts;
    if (stream.num && *stream.num != 0)
        parts << QStringLiteral("Channel %1").arg(*stream.num);
    const QString category = m_catGrid->displayName(stream.categoryId.isEmpty() ? CategoryId() : CategoryId(stream.categoryId));
    if (!category.isEmpty())
        parts << category;
    m_watchInfo->setChannel(cleanOr(stream.name), parts.join(QStringLiteral("  ·  ")), cachedRowLogo(stream.icon), m_favIds.contains(stream.id), stream.num);
    syncNeighbours();
}

void MainWindow::syncNeighbours()
{
    // The channel keys beside play name the channels Up and Down would zap to: the shown rows either side of the one playing.
    const std::optional<qint64> playing = playingLiveId();
    const std::optional<int> row = playing ? rowForStreamId(*playing) : std::nullopt;
    const auto at = [this](std::optional<int> target) -> std::pair<QString, QString> {
        if (!target || *target < 0 || *target >= m_channels.size())
            return {};
        const Stream &s = m_channels.at(*target);
        return {s.num && *s.num != 0 ? QString::number(*s.num) : QString(), cleanOr(s.name)};
    };
    syncSecondNeighbours();
    if (!row || shownRows().size() < 2) {
        m_watchInfo->setNeighbours({}, {}, {}, {});
        m_videoContainer->osd->setNeighbours({}, {}, {}, {});
        return;
    }
    const auto [prevNum, prevName] = at(stepRow(row, -1, true));
    const auto [nextNum, nextName] = at(stepRow(row, 1, true));
    m_watchInfo->setNeighbours(prevNum, prevName, nextNum, nextName);
    m_videoContainer->osd->setNeighbours(prevNum, prevName, nextNum, nextName);
}

void MainWindow::watchToggleFavorite()
{
    const std::optional<Stream> &current = m_controller->currentStream();
    if (current && current->kind == QLatin1String("live"))
        toggleFavorite(*current);
}

// ------------------------------------------------------------------------------- categories --- //
void MainWindow::syncCatButtonText(QListWidgetItem *current)
{
    // Keeps the pane's title in sync with the category model's current row.
    if (!current)
        return;
    const QVariant id = current->data(kRoleId);
    const QString name = m_catGrid->displayName(id.isValid() ? CategoryId(id.toString()) : CategoryId());
    m_catBtn->setFullText(name.isEmpty() ? current->text() : name);
}

void MainWindow::loadCategories()
{
    setStatus(QStringLiteral("Loading categories…"));
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    const int gen = m_profileGen;
    if (m_channels.isEmpty())
        setChannelState(QStringLiteral("loading"));
    // Deliberately uncached: startup, Retry and a profile switch want it fresh.
    workers::runAsync(
        this, [client] { return client->getCategories(); },
        [this, gen](const QList<Category> &categories) {
            if (gen == m_profileGen)
                onCategories(categories);
        },
        [this, gen](const std::exception_ptr &error) {
            if (gen != m_profileGen)
                return;  // the old account's answer
            m_chanLoadingTimer.stop();
            setChannelState(QStringLiteral("error"));
            if (m_pendingRestoreStream && !channelUnderway())
                m_videoContainer->clearStatus();
            onNetError(error);
        });
}

void MainWindow::onCategories(const QList<Category> &categories)
{
    perf_trace::mark("categories");
    hideNetBanner();  // the provider is answering again
    m_categories = categories;
    const QIcon catIcon = icons::categoryIcon(theme::TEXT_DIM);
    const QIcon favIcon = icons::favoriteIcon();
    {
        const QSignalBlocker block(m_listCat);
        m_listCat->clear();
        auto *favItem = new QListWidgetItem(favIcon, favLabel());
        favItem->setData(kRoleId, FAV_CAT);
        m_listCat->addItem(favItem);
        auto *recentItem = new QListWidgetItem(catIcon, QStringLiteral("Recently watched"));
        recentItem->setData(kRoleId, RECENT_CAT);
        m_listCat->addItem(recentItem);
        m_listCat->addItem(new QListWidgetItem(catIcon, QStringLiteral("All channels")));  // its id is invalid: nothing is every channel
        for (const Category &category : categories) {
            auto *item = new QListWidgetItem(catIcon, textfmt::cleanName(category.name));
            item->setData(kRoleId, category.id);
            m_listCat->addItem(item);
        }
    }
    setStatus(QStringLiteral("%1 categories").arg(categories.size()));
    m_home->setActiveMeta(categories.isEmpty() ? std::nullopt : std::optional<int>(static_cast<int>(categories.size())));
    m_home->setSearchCategories(categories);
    pushHomeStats();
    m_catGrid->setCategories(categories);
    syncRailPins();
    // Per-category counts come from the full channel index, one metadata call shared with Search, Home and the Guide; after the first category loads, so
    // it never competes with it.
    QTimer::singleShot(1500, this, &MainWindow::loadSearchIndex);

    // The initial category: restored, else the first real one, else Favorites. Rows: 0 Favorites, 1 Recently watched, 2 All channels, 3 and up categories.
    int targetRow = 0;
    if (m_pendingRestoreCat) {
        for (int row = 0; row < m_listCat->count(); ++row) {
            const QVariant id = m_listCat->item(row)->data(kRoleId);
            if (id.isValid() && id.toString() == *m_pendingRestoreCat) {
                targetRow = row;
                break;
            }
        }
        if (!m_pendingRestoreStream)
            m_pendingRestoreCat.reset();  // nothing left to restore after this: from here category picks save
    } else if (!categories.isEmpty()) {
        targetRow = 3;  // the first real category, skipping the pseudo ones and the heavy All
    }
    m_listCat->setCurrentRow(targetRow);  // triggers onCategoryChanged
}

void MainWindow::onCategoryChanged(QListWidgetItem *current)
{
    if (!current)
        return;
    const QVariant value = current->data(kRoleId);
    const CategoryId id = value.isValid() ? CategoryId(value.toString()) : CategoryId();
    m_listFromTop = true;
    if (id == FAV_CAT)
        showFavorites();
    else if (id == RECENT_CAT)
        showRecent();
    else
        loadStreams(id);
    if (id && !id->isEmpty() && !isPseudoCat(*id) && !m_pendingRestoreCat) {
        m_config->state.lastCategoryId = *id;
        queueConfigSave();
    }
}

void MainWindow::selectCategory(const CategoryId &id)
{
    // The grid picked this category: drive the headless category model, the same currentRow-to-onCategoryChanged path as ever.
    for (int row = 0; row < m_listCat->count(); ++row) {
        const QVariant value = m_listCat->item(row)->data(kRoleId);
        if ((value.isValid() ? CategoryId(value.toString()) : CategoryId()) == id) {
            if (row != m_listCat->currentRow())
                m_listCat->setCurrentRow(row);
            break;
        }
    }
}

void MainWindow::openCategory(const CategoryId &id)
{
    // A category tile was picked: its channels beside the video.
    if (!m_edFilter->text().isEmpty())
        m_edFilter->clear();
    selectCategory(id);
    m_liveStack->setCurrentWidget(m_liveSplit);
    m_listChan->setFocus(Qt::OtherFocusReason);
}

void MainWindow::searchAllChannels(const QString &text)
{
    // The grid's "Search channels for ...": All channels, filtered by the text.
    selectCategory(std::nullopt);
    m_liveStack->setCurrentWidget(m_liveSplit);
    m_edFilter->setText(text);
    applyChannelFilter();
    m_edFilter->setFocus(Qt::OtherFocusReason);
}

void MainWindow::syncRailPins()
{
    int liveRecent = 0;
    for (const Stream &stream : std::as_const(m_recent))
        liveRecent += stream.kind == QLatin1String("live") ? 1 : 0;
    m_catGrid->setPinCounts(static_cast<int>(m_favorites.size()), liveRecent);
}

CategoryId MainWindow::currentCategoryId() const
{
    const QListWidgetItem *current = m_listCat->currentItem();
    if (!current)
        return std::nullopt;
    const QVariant value = current->data(kRoleId);
    return value.isValid() ? CategoryId(value.toString()) : CategoryId();
}

// --------------------------------------------------------------------------------- channels --- //
void MainWindow::loadStreams(const CategoryId &id)
{
    const int gen = ++m_channelGeneration;
    setStatus(QStringLiteral("Loading channels…"));
    m_chanStateGen = gen;
    m_chanLoadingTimer.start();  // shows "Loading channels..." if slow
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    const QString categoryId = id.value_or(QString());
    cachedFetch(
        id ? QStringLiteral("live|cat|") + *id : QStringLiteral("live|all"), [client, categoryId] { return client->getStreams(categoryId); },
        [this, gen](const QList<Stream> &streams) { onStreams(streams, gen); }, [this, gen](const std::exception_ptr &error) { onStreamsError(error, gen); }, CACHE_TTL_LIVE_S);
}

void MainWindow::onStreams(const QList<Stream> &streams, int generation)
{
    if (generation != m_channelGeneration)
        return;  // a newer category selection superseded this fetch
    hideNetBanner();  // the provider is answering again
    m_channels = streams;
    setStatus(QStringLiteral("%1 channels").arg(streams.size()));
    populateChannels();
}

void MainWindow::onStreamsError(const std::exception_ptr &error, int generation)
{
    if (generation != m_channelGeneration)
        return;  // a newer category or profile superseded this fetch
    m_chanLoadingTimer.stop();
    setChannelState(QStringLiteral("error"));
    if (m_pendingRestoreStream) {
        m_pendingRestoreStream.reset();
        if (!channelUnderway())
            m_videoContainer->clearStatus();
    }
    onNetError(error);
}

void MainWindow::showFavorites()
{
    // The favorites list, locally, with no server fetch.
    ++m_channelGeneration;
    m_channels = m_favorites;
    setStatus(QStringLiteral("%1 favorites").arg(m_channels.size()));
    populateChannels();
}

void MainWindow::showRecent()
{
    // Recently watched live channels, newest first: local, no fetch.
    ++m_channelGeneration;
    m_channels.clear();
    for (const Stream &stream : std::as_const(m_recent))
        if (stream.kind == QLatin1String("live"))
            m_channels.append(stream);
    setStatus(QStringLiteral("%1 recently watched").arg(m_channels.size()));
    populateChannels();
}

// Fills the channel list from m_channels. Items carry data only, the cleaned name, with EPG and logo roles filled lazily for on-screen rows, and ChannelDelegate
// paints them, so even a 15k "All channels" list builds in well under a second.
void MainWindow::populateChannels()
{
    perf_trace::mark("channels_listed");
    m_chanLoadingTimer.stop();
    QStringList names;
    names.reserve(m_channels.size());
    m_rowById.clear();
    m_rowById.reserve(m_channels.size());
    m_chanKeys.clear();
    m_chanKeys.reserve(m_channels.size());
    for (qsizetype row = 0; row < m_channels.size(); ++row) {
        const Stream &stream = m_channels.at(row);
        names << textfmt::cleanName(stream.name);
        m_rowById.insert(stream.id, static_cast<int>(row));
        m_chanKeys << textfmt::casefold(names.last());
    }
    m_filterRows.reset();
    m_epgQueue.clear();
    m_listChan->setUpdatesEnabled(false);
    m_listChan->clear();
    m_listChan->addItems(names);
    if (m_listFromTop) {
        // clear() and addItems() in one go never shrink the scroll range, so the previous category's offset would carry over to this one. A
        // refill of the same list (a favourite toggled) keeps it.
        m_listFromTop = false;
        motion::animateBar(m_listChan->verticalScrollBar(), 0, 0);
    }
    m_listChan->setUpdatesEnabled(true);
    applyChannelFilter();  // re-applies any typed filter, the state and EPG

    // Restore the last-watched channel, once, else keep the playing channel selected if it's in this category.
    if (m_pendingRestoreStream) {
        const qint64 id = *m_pendingRestoreStream;
        const std::optional<int> row = rowForStreamId(id);
        m_pendingRestoreStream.reset();
        m_pendingRestoreCat.reset();
        // afterShow may have started it from its history entry already: then the list only selects its row.
        const bool early = playingLiveId() == id || (m_playAfterShow && m_playAfterShow->id == id);
        if (row) {
            m_listChan->setCurrentRow(*row);
            if (!early)
                playStream(m_channels.at(*row));  // "Tuning in..." takes over
            return;
        }
        // Not in this list. The last category opened needn't be the last channel's (one can browse another while a channel plays), so the
        // channel is gone only if this list is its own category, or all channels. Otherwise it plays on, started from its history entry.
        const CategoryId listed = currentCategoryId();
        const std::optional<Stream> ours = !early ? std::nullopt : m_playAfterShow ? m_playAfterShow : m_controller->currentStream();
        if (ours && listed && *listed != ours->categoryId)
            return;
        // The saved channel is gone.
        if (early) {
            m_playAfterShow.reset();
            m_controller->stop();
        }
        m_videoContainer->clearStatus();
    }
    const std::optional<qint64> playing = playingLiveId();
    const std::optional<int> row = playing ? rowForStreamId(*playing) : std::nullopt;
    if (row) {
        m_listChan->setCurrentRow(*row);
        m_listChan->scrollToItem(m_listChan->item(*row), QAbstractItemView::PositionAtCenter);
    }
}

std::optional<int> MainWindow::rowForStreamId(qint64 id) const
{
    const auto found = m_rowById.constFind(id);
    if (found == m_rowById.constEnd())
        return std::nullopt;
    return found.value();
}

bool MainWindow::channelUnderway() const
{
    return playingLiveId().has_value() || m_playAfterShow.has_value();
}

const Stream *MainWindow::streamAtRow(int row) const
{
    return row >= 0 && row < m_channels.size() ? &m_channels.at(row) : nullptr;
}

std::optional<qint64> MainWindow::playingLiveId() const
{
    if (m_previewId)
        return m_previewId;
    const std::optional<Stream> &current = m_controller->currentStream();
    return current ? std::optional<qint64>(current->id) : std::nullopt;
}

void MainWindow::resetChannelList()
{
    // A profile switch drops the channel list and every provider-scoped cache: stream ids and logo URLs belong to the old account, and cached EPG text could
    // otherwise land on a channel with the same id.
    m_channels.clear();
    m_rowById.clear();
    m_chanKeys.clear();
    m_filterRows.reset();
    m_listChan->clear();
    m_epgCache->clear();
    m_epgFetching.clear();
    m_epgQueue.clear();
    ++m_epgEpoch;  // in-flight EPG and logo answers are now stale
    m_iconList.clear();
    m_iconIndex.clear();
    m_iconFetching.clear();
    m_iconFailed.clear();
    m_homeLogoList.clear();
    m_homeLogoIndex.clear();
    m_homeLogoBytes = 0;
    m_cardLogoWaiters.clear();
    updateChannelCount();
    setChannelState(QStringLiteral("loading"));
}

void MainWindow::showChannelsLoading()
{
    if (m_chanStateGen == m_channelGeneration)
        setChannelState(QStringLiteral("loading"));
}

void MainWindow::setChannelState(const QString &state)
{
    // Swaps the list for a centred message; an empty state shows the list.
    if (state.isEmpty()) {
        m_chanStack->setCurrentWidget(m_listChan);
        return;
    }
    const QString query = m_edFilter->text().trimmed();
    const CategoryId id = currentCategoryId();
    QString icon;
    QString title;
    QString hint;
    QString action;
    QString label;
    QString actionIcon;
    if (state == QLatin1String("loading")) {
        title = QStringLiteral("Loading channels…");
    } else if (state == QLatin1String("error")) {
        icon = QStringLiteral("unreachable");
        actionIcon = QStringLiteral("reload");
        title = QStringLiteral("Couldn't load channels");
        hint = QStringLiteral("The provider didn't answer. Check your connection and try again.");
        action = QStringLiteral("retry");
        label = QStringLiteral("Try again");
    } else if (state == QLatin1String("empty")) {
        if (id == FAV_CAT) {
            icon = QStringLiteral("favorite");
            title = QStringLiteral("No favorites yet");
            hint = QStringLiteral("Right-click any channel and choose Add to Favorites to pin it here.");
        } else if (id == RECENT_CAT) {
            icon = QStringLiteral("recent");
            title = QStringLiteral("Nothing watched yet");
            hint = QStringLiteral("Channels you watch show up here.");
        } else {
            icon = QStringLiteral("all_channels");
            title = QStringLiteral("No channels in this category");
        }
    } else {  // nomatch
        icon = QStringLiteral("filter");
        title = QStringLiteral("No matches for “%1”").arg(query);
        hint = QStringLiteral("Try a shorter name, or clear the filter.");
        action = QStringLiteral("clear");
        label = QStringLiteral("Clear filter");
        actionIcon = QStringLiteral("close");
    }
    const bool loading = state == QLatin1String("loading");
    m_chanSkeleton->setVisible(loading);
    m_chanEmpty->setVisible(!loading);
    m_chanEmpty->setContent(icon, title, hint, label, actionIcon);
    m_chanStateAction = action;
    m_chanStack->setCurrentWidget(m_chanState);
}

void MainWindow::onChannelStateAction()
{
    if (m_chanStateAction == QLatin1String("clear")) {
        m_edFilter->clear();
        applyChannelFilter();
        m_edFilter->setFocus();
    } else if (m_chanStateAction == QLatin1String("retry")) {
        if (QListWidgetItem *current = m_listCat->currentItem())
            onCategoryChanged(current);
        else
            loadCategories();
    }
}

void MainWindow::updateChannelCount()
{
    // The meta line under the title: "24 channels" with a mono count, "12 of 412 channels" while filtering.
    const qsizetype total = m_channels.size();
    const qsizetype shown = m_filterRows ? m_filterRows->size() : total;
    const QLocale commas(QLocale::English);
    const QString mono = QStringLiteral("font-feature-settings:'tnum';");
    QString count = QStringLiteral("<span style=\"%1\">%2</span>").arg(mono, commas.toString(shown));
    if (shown != total)
        count += QStringLiteral(" of <span style=\"%1\">%2</span>").arg(mono, commas.toString(total));
    if (total == 0) {
        m_chanCount->setText({});
        return;
    }
    m_chanCount->setText(QStringLiteral("<span style=\"color:%1; font-size:14px;\">%2 %3</span>").arg(theme::TEXT_DIM, count, total == 1 ? QStringLiteral("channel") : QStringLiteral("channels")));
}

void MainWindow::onChannelClicked(QListWidgetItem *item)
{
    const int row = m_listChan->row(item);
    if (row < 0 || row >= m_channels.size() || m_chanDelegate->takeStarClick(row))
        return;
    const Stream stream = m_channels.at(row);
    // A double-click delivers clicked, activated and clicked: don't restart the stream the first click just started.
    const double now = monotonic();
    // With two screens, the selected one takes the channel.
    const bool second = m_screens->isDual() && m_screens->selected() == 1;
    if (m_lastClickId == stream.id && now - m_lastClickAt < 1.0 && (second ? secondLiveId() : playingLiveId()) == stream.id)
        return;
    m_lastClickId = stream.id;
    m_lastClickAt = now;
    if (second)
        playSecond(stream);
    else
        playStream(stream);
}

void MainWindow::playStream(const Stream &stream)
{
    if (stream.kind != QLatin1String("live")) {
        // buildUrl is the /live/ endpoint: a movie id there tunes an unrelated channel, since the id spaces are independent.
        qCWarning(lcMain).noquote() << "Refusing to play non-live item as a channel:" << stream.name;
        return;
    }
    if (!m_shown) {
        // No video surface, mpv's render context, before the first show: mpv would open the stream without a video output. afterShow plays it.
        m_playAfterShow = stream;
        return;
    }
    m_playAfterShow.reset();
    const QString format = m_hlsFallbackIds.contains(stream.id) ? QStringLiteral("m3u8") : m_streamFormat;
    m_controller->load(stream, m_client->buildUrl(stream, format));
    m_config->state.lastStreamId = stream.id;
    if (!stream.categoryId.isEmpty())
        m_config->state.lastCategoryId = stream.categoryId;
    queueConfigSave();  // the last channel survives a crash or kill
    recordRecent(stream);
    fetchNowPlaying(stream);
}

void MainWindow::onChannelMenu(const QPoint &pos)
{
    QListWidgetItem *item = m_listChan->itemAt(pos);
    if (!item)
        return;
    const int row = m_listChan->row(item);
    if (row < 0 || row >= m_channels.size())
        return;
    const Stream stream = m_channels.at(row);
    const bool isFav = m_favIds.contains(stream.id);
    QMenu menu(this);
    menu.setMinimumWidth(260);
    const QString category = textfmt::cleanName(stream.category);
    addHeader(&menu, stream.name, category.isEmpty() ? QStringLiteral("Live channel") : category, stream.num && *stream.num != 0 ? QString::number(*stream.num) : textfmt::initials(stream.name, 2));
    // Drawn icons, never a text star: it isn't in the bundled fonts, and rendered as a tofu box.
    const bool playing = playingLiveId() == stream.id;
    const bool dual = m_screens->isDual();
    QAction *play = menu.addAction(ambient::qicon(QStringLiteral("play"), 18),
                                   playing ? (dual ? QStringLiteral("On the left screen") : QStringLiteral("Playing now"))
                                           : (dual ? QStringLiteral("Play on the left screen") : QStringLiteral("Play channel")));
    play->setEnabled(!playing);
    connect(play, &QAction::triggered, this, [this, stream] {
        playStream(stream);
        m_screens->setSelected(0);
    });
    const bool onSecond = dual && secondLiveId() == stream.id;
    QAction *side = menu.addAction(ambient::qicon(QStringLiteral("multiscreen"), 18),
                                   onSecond ? QStringLiteral("On the right screen") : (dual ? QStringLiteral("Play on the right screen") : QStringLiteral("Watch side by side")));
    side->setEnabled(!onSecond);
    connect(side, &QAction::triggered, this, [this, stream] {
        playSecond(stream);
        m_screens->setSelected(1);
    });
    QAction *action = isFav ? menu.addAction(ambient::qicon(QStringLiteral("favorite_on"), 18), QStringLiteral("Remove from Favorites"))
                            : menu.addAction(ambient::qicon(QStringLiteral("favorite"), 18), QStringLiteral("Add to Favorites"));
    connect(action, &QAction::triggered, this, [this, stream] { toggleFavorite(stream); });
    menu.exec(m_listChan->viewport()->mapToGlobal(pos));
}

// ---------------------------------------------------------------------------- multi-screen --- //
void MainWindow::ensureSecondScreen()
{
    if (m_container2)
        return;
    // Made on first use: a second decoder and video output cost nothing until then.
    m_prefs2 = m_config->player;
    m_video2 = new MpvGlWidget(buildMpvOptions(m_prefs2));
    m_controller2 = new PlayerController(m_video2->mpv(), &m_prefs2, this);
    m_container2 = new VideoContainer(m_video2, m_controller2);
    m_container2->setSharing(true);
    m_container2->setFocusPolicy(Qt::StrongFocus);
    m_container2->setIdle(true, QStringLiteral("Pick a second channel"), QStringLiteral("Click one in the list, or drag it here"));
    connect(m_container2, &VideoContainer::fullscreenRequested, this, [this] { setFullscreenMode(!m_isFullscreen); });
    connect(m_container2, &VideoContainer::skipBackRequested, this, [this] { zapSecond(-1); });
    connect(m_container2, &VideoContainer::skipForwardRequested, this, [this] { zapSecond(1); });
    // mpv needs the video output before it opens a stream: a channel picked before the screen is first drawn waits here.
    connect(m_video2, &MpvGlWidget::renderReady, this, [this] {
        if (m_pending2 && m_screens->isDual())
            playSecond(*m_pending2);
    });
    connect(m_controller2, &PlayerController::stateChanged, this, [this](const QString &message) {
        if (message.startsWith(QLatin1String("Failed to load ")))
            m_container2->clearStatus();
    });
    // A refusal is most likely the account's limit, which more tries won't change: say so after two rather than seven.
    connect(m_controller2->watchdog(), &ReconnectWatchdog::reconnecting, this, [this, usual = m_controller2->watchdog()->maxAttempts()] {
        m_controller2->watchdog()->setMaxAttempts(secondRefused() ? 2 : usual);
    });
    // After the container's own connection, so this panel's text wins.
    connect(m_controller2->watchdog(), &ReconnectWatchdog::failed, this, &MainWindow::onSecondFailed);

    auto *menu = new QMenu(this);
    menu->setMinimumWidth(290);
    m_gearHeader2 = addHeader(menu, QString()).second;
    m_actReload2 = menu->addAction(ambient::qicon(QStringLiteral("reload"), 18), QStringLiteral("Reload channel"));
    connect(m_actReload2, &QAction::triggered, this, [this] { m_controller2->retry(); });
    m_actSwap = menu->addAction(ambient::qicon(QStringLiteral("multiscreen"), 18), QStringLiteral("Swap the screens"));
    connect(m_actSwap, &QAction::triggered, this, &MainWindow::swapScreens);
    menu->addSeparator();
    QAction *close = menu->addAction(ambient::qicon(QStringLiteral("close"), 18), QStringLiteral("Close this screen\tS"));
    connect(close, &QAction::triggered, this, [this] { setMultiScreen(false); });
    connect(menu, &QMenu::aboutToShow, this, &MainWindow::syncSecondGearMenu);
    m_container2->gearBtn->setMenu(menu);
    m_screens->setSecond(m_container2);
}

void MainWindow::setMultiScreen(bool on)
{
    if (on == m_screens->isDual())
        return;
    if (on) {
        if (m_isPip)
            setPipMode(false);
        ensureSecondScreen();
        m_container2->setFullscreen(m_isFullscreen);
        m_screens->setDual(true);
        m_screens->setSelected(1);  // the next channel picked fills the new screen
    } else {
        m_pending2.reset();
        m_secondNowTarget = 0;
        m_controller2->stop();
        m_screens->setDual(false);
    }
    m_videoContainer->setSharing(on);
    syncLiveChrome();
    syncMultiAction();
    m_listChan->viewport()->update();
    if (!on)
        return;
    m_videoContainer->showOsd();
    const std::optional<qint64> limit = m_userInfo ? jsonutil::toInt((*m_userInfo)[QLatin1String("max_connections")]) : std::nullopt;
    if (limit == 1)
        notify(QStringLiteral("Your account allows one stream at a time, so a second channel may not play."), 8000, QStringLiteral("warning"));
}

void MainWindow::syncMultiAction()
{
    m_actMulti->setText(m_screens->isDual() ? QStringLiteral("Close the second screen\tS") : QStringLiteral("Multi-screen\tS"));
}

void MainWindow::syncSecondGearMenu()
{
    const std::optional<Stream> &current = m_controller2->currentStream();
    if (current) {
        const bool numbered = current->num && *current->num != 0;
        m_gearHeader2->set(current->name, QStringLiteral("Second screen"), numbered ? QString::number(*current->num) : textfmt::initials(current->name, 2));
    }
    m_actReload2->setEnabled(current.has_value());
    m_actSwap->setEnabled(current && m_controller->currentStream());
}

std::optional<qint64> MainWindow::secondLiveId() const
{
    if (!m_controller2 || !m_controller2->currentStream())
        return std::nullopt;
    return m_controller2->currentStream()->id;
}

PlayerController *MainWindow::activeController() const
{
    return m_screens->selected() == 1 ? m_controller2 : m_controller;
}

VideoContainer *MainWindow::activeContainer() const
{
    return m_screens->selected() == 1 ? m_container2 : m_videoContainer;
}

void MainWindow::playSecond(const Stream &stream)
{
    if (stream.kind != QLatin1String("live"))
        return;  // see playStream
    setMultiScreen(true);
    if (!m_video2->hasRenderContext()) {
        m_pending2 = stream;
        return;
    }
    m_pending2.reset();
    const QString format = m_hlsFallbackIds.contains(stream.id) ? QStringLiteral("m3u8") : m_streamFormat;
    m_controller2->load(stream, m_client->buildUrl(stream, format));
    recordRecent(stream);
    syncSecondNeighbours();
    fetchSecondNowPlaying(stream);
    m_listChan->viewport()->update();
}

void MainWindow::fetchSecondNowPlaying(const Stream &stream)
{
    const qint64 id = stream.id;
    m_secondNowTarget = id;
    if (!stream.icon.isEmpty()) {
        loadCardLogo(
            stream.icon,
            [this, id](const QPixmap &pixmap) {
                if (secondLiveId() == id) {
                    m_container2->nowPlaying->setLogo(pixmap);
                    m_container2->channelLabel->setLogo(pixmap);
                }
            },
            ART_PRIORITY);
    }
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    workers::runAsync(
        this, [client, id] { return client->getShortEpg(id, 4); },
        [this, id](const QJsonArray &listings) {
            if (m_secondNowTarget != id || secondLiveId() != id)
                return;
            const NowProgramme programme = nowProgramme(listings);
            m_container2->nowPlaying->setProgram(programme.title, programme.start, programme.end, programme.fraction);
        },
        [](const std::exception_ptr &) {});
}

void MainWindow::zapSecond(int delta)
{
    if (m_channels.isEmpty())
        return;
    const std::optional<qint64> playing = secondLiveId();
    std::optional<int> row = playing ? rowForStreamId(*playing) : std::nullopt;
    if (!row)
        row = m_listChan->currentRow();
    const std::optional<int> target = stepRow(row, delta, true);
    if (!target || *target < 0 || *target >= m_channels.size())
        return;
    m_listChan->setCurrentRow(*target);
    m_listChan->scrollToItem(m_listChan->item(*target));
    playSecond(m_channels.at(*target));
}

void MainWindow::syncSecondNeighbours()
{
    if (!m_container2)
        return;
    const std::optional<qint64> playing = secondLiveId();
    const std::optional<int> row = playing ? rowForStreamId(*playing) : std::nullopt;
    if (!row || shownRows().size() < 2) {
        m_container2->osd->setNeighbours({}, {}, {}, {});
        return;
    }
    const auto at = [this](std::optional<int> target) -> std::pair<QString, QString> {
        if (!target || *target < 0 || *target >= m_channels.size())
            return {};
        const Stream &s = m_channels.at(*target);
        return {s.num && *s.num != 0 ? QString::number(*s.num) : QString(), cleanOr(s.name)};
    };
    const auto [prevNum, prevName] = at(stepRow(row, -1, true));
    const auto [nextNum, nextName] = at(stepRow(row, 1, true));
    m_container2->osd->setNeighbours(prevNum, prevName, nextNum, nextName);
}

bool MainWindow::secondRefused() const
{
    return m_controller2->lastError().startsWith(QLatin1String("The server refused the connection"));  // describeLoadError's words
}

void MainWindow::onSecondFailed()
{
    // The usual reason a second stream is refused while the first plays is the account's limit: say so.
    if (secondRefused())
        m_container2->reconnect->showFailed(QStringLiteral("Second stream refused"),
                                            QStringLiteral("Your account may not allow two streams at a time. Close this screen, or ask your provider for another connection."));
}

void MainWindow::onStreamDropped(qint64 id, int screen)
{
    const std::optional<int> row = rowForStreamId(id);
    if (!row || *row >= m_channels.size())
        return;
    const Stream stream = m_channels.at(*row);
    if (screen == 1)
        playSecond(stream);
    else
        playStream(stream);
    m_screens->setSelected(screen);
}

void MainWindow::swapScreens()
{
    const std::optional<Stream> left = m_controller->currentStream();
    const std::optional<Stream> right = m_controller2->currentStream();
    if (!left || !right)
        return;
    playStream(*right);
    playSecond(*left);
}

// A press on a row that moves far enough becomes a drag. Moves before that are eaten, or the list would drag its selection along.
bool MainWindow::onChannelListMouse(QEvent *event)
{
    if (event->type() == QEvent::MouseButtonPress || event->type() == QEvent::MouseButtonRelease) {
        auto *mouse = static_cast<QMouseEvent *>(event);
        m_dragStart.reset();
        if (event->type() == QEvent::MouseButtonPress && mouse->button() == Qt::LeftButton) {
            if (QListWidgetItem *item = m_listChan->itemAt(mouse->position().toPoint())) {
                m_dragStart = mouse->position().toPoint();
                m_dragRow = m_listChan->row(item);
            }
        }
        return false;
    }
    if (event->type() != QEvent::MouseMove || !m_dragStart)
        return false;
    auto *mouse = static_cast<QMouseEvent *>(event);
    if (!(mouse->buttons() & Qt::LeftButton)) {
        m_dragStart.reset();
        return false;
    }
    if ((mouse->position().toPoint() - *m_dragStart).manhattanLength() >= QApplication::startDragDistance()) {
        m_dragStart.reset();
        startChannelDrag(m_dragRow);
    }
    return true;
}

void MainWindow::startChannelDrag(int row)
{
    if (row < 0 || row >= m_channels.size())
        return;
    const Stream stream = m_channels.at(row);
    auto *mime = new QMimeData;
    mime->setData(QLatin1String(MultiScreen::MIME_STREAM), QByteArray::number(stream.id));
    // The channel's name on a dark pill follows the cursor.
    const QFont font = theme::font(14, 600);
    const QFontMetrics metrics(font);
    const QString name = metrics.elidedText(cleanOr(stream.name), Qt::ElideRight, 240);
    const QSize size(metrics.horizontalAdvance(name) + 32, 36);
    const qreal dpr = devicePixelRatioF();
    QPixmap pill(size * dpr);
    pill.setDevicePixelRatio(dpr);
    pill.fill(Qt::transparent);
    {
        QPainter p(&pill);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(QColor(255, 255, 255, 60));
        p.setBrush(QColor(20, 20, 24, 235));
        p.drawRoundedRect(QRectF(0.5, 0.5, size.width() - 1, size.height() - 1), 17, 17);
        p.setPen(Qt::white);
        p.setFont(font);
        p.drawText(QRect(QPoint(), size), Qt::AlignCenter, name);
    }
    auto *drag = new QDrag(m_listChan);
    drag->setMimeData(mime);
    drag->setPixmap(pill);
    drag->setHotSpot(QPoint(16, 18));
    drag->exec(Qt::CopyAction);
}

void MainWindow::toggleFavorite(const Stream &stream)
{
    if (stream.kind != QLatin1String("live"))
        return;  // favorites are a live-channel list
    const QList<Stream> before = m_favorites;
    const QSet<qint64> beforeIds = m_favIds;
    if (m_favIds.contains(stream.id)) {
        m_favIds.remove(stream.id);
        m_favorites.removeIf([&stream](const Stream &s) { return s.id == stream.id; });
    } else {
        m_favIds.insert(stream.id);
        m_favorites.append(stream);
    }
    QJsonArray rows;
    for (const Stream &s : std::as_const(m_favorites))
        rows.append(streamToDict(s));
    if (!config::saveFavorites(profileName(), rows)) {
        // Nothing was written: don't show a star that won't survive a restart.
        m_favorites = before;
        m_favIds = beforeIds;
        notify(QStringLiteral("Couldn't save favorites — check that %APPDATA%\\IPTVPlayer is writable."), 6000, QStringLiteral("warning"));
        return;
    }
    updateFavCategoryLabel();
    m_listChan->viewport()->update();
    const std::optional<Stream> &current = m_controller->currentStream();
    if (current && current->id == stream.id)
        m_watchInfo->setFavorite(m_favIds.contains(stream.id));
    // Refresh if the Favorites view is showing.
    if (currentCategoryId() == FAV_CAT)
        showFavorites();
}

QString MainWindow::favLabel() const
{
    // The list item carries the star icon; the text stays emoji-free.
    return QStringLiteral("Favorites (%1)").arg(m_favorites.size());
}

void MainWindow::updateFavCategoryLabel()
{
    if (m_listCat->count() && m_listCat->item(0)->data(kRoleId).toString() == FAV_CAT) {
        const QString label = favLabel();
        m_listCat->item(0)->setText(label);
        if (currentCategoryId() == FAV_CAT)
            m_catBtn->setFullText(label);
    }
    syncRailPins();
}

// Shows only rows whose cleaned name contains the typed text. It matches against the casefolded names and only touches rows whose hidden state actually changes,
// so re-filtering a 15k list is a cheap string scan. Then it swaps in the right column state and refreshes the on-screen rows.
void MainWindow::applyChannelFilter()
{
    m_filterTimer.stop();
    const QString text = textfmt::casefold(m_edFilter->text().trimmed());
    const int count = m_listChan->count();
    std::optional<QList<int>> shown;
    if (!text.isEmpty()) {
        QList<int> rows;
        for (qsizetype row = 0; row < m_chanKeys.size(); ++row)
            if (m_chanKeys.at(row).contains(text))
                rows.append(static_cast<int>(row));
        shown = rows;
    }
    if (shown != m_filterRows) {
        // Both are sorted: walk them together. Nothing means every row.
        const auto visibleIn = [count](const std::optional<QList<int>> &rows) {
            QList<bool> visible(count, !rows.has_value());
            if (rows)
                for (const int row : *rows)
                    if (row < count)
                        visible[row] = true;
            return visible;
        };
        const QList<bool> now = visibleIn(shown);
        const QList<bool> was = visibleIn(m_filterRows);
        m_listChan->setUpdatesEnabled(false);
        for (int row = 0; row < count; ++row)
            if (now.at(row) != was.at(row))
                m_listChan->setRowHidden(row, !now.at(row));
        m_listChan->setUpdatesEnabled(true);
    }
    m_filterRows = shown;
    syncNeighbours();
    if (count == 0)
        setChannelState(QStringLiteral("empty"));
    else if (shown && shown->isEmpty())
        setChannelState(QStringLiteral("nomatch"));
    else
        setChannelState({});
    updateChannelCount();
    m_visibleTimer.start();  // the rows on screen changed: fetch EPG and logos
}

QList<int> MainWindow::shownRows() const
{
    if (m_filterRows)
        return *m_filterRows;
    QList<int> all(m_listChan->count());
    std::iota(all.begin(), all.end(), 0);
    return all;
}

// The shown row delta positions from row, or from the first or last shown row with no current row. It clamps or wraps.
std::optional<int> MainWindow::stepRow(std::optional<int> row, int delta, bool wrap) const
{
    const QList<int> rows = shownRows();
    const int n = static_cast<int>(rows.size());
    if (n == 0)
        return std::nullopt;
    if (!row || *row < 0)
        return delta > 0 ? rows.first() : rows.last();
    const int pos = static_cast<int>(std::lower_bound(rows.begin(), rows.end(), *row) - rows.begin());
    const bool onRow = pos < n && rows.at(pos) == *row;
    if (!onRow && delta > 0)
        delta -= 1;  // the current row is filtered out: the next shown row is at pos
    int target = pos + delta;
    target = wrap ? ((target % n) + n) % n : qBound(0, target, n - 1);
    return rows.at(target);
}

// List navigation from inside the filter box: Up, Down, PgUp and PgDn move the list cursor, never the player, Enter plays the highlighted channel, and Esc clears the
// filter or hands focus to the list.
bool MainWindow::onFilterKey(QKeyEvent *event)
{
    const int key = event->key();
    const bool moves = key == Qt::Key_Down || key == Qt::Key_Up || key == Qt::Key_PageDown || key == Qt::Key_PageUp;
    const bool enter = key == Qt::Key_Return || key == Qt::Key_Enter;
    if ((moves || enter) && m_filterTimer.isActive())
        applyChannelFilter();  // act on what's been typed so far; plain text keys leave the debounce alone
    if (moves) {
        const int page = qMax(1, m_listChan->viewport()->height() / kRowPitch - 1);
        const int delta = key == Qt::Key_Down ? 1 : key == Qt::Key_Up ? -1 : key == Qt::Key_PageDown ? page : -page;
        int current = m_listChan->currentRow();
        const QListWidgetItem *item = current >= 0 ? m_listChan->item(current) : nullptr;
        if (!item || item->isHidden())
            current = -1;
        const std::optional<int> target = stepRow(current, delta, false);
        if (target) {
            m_listChan->setCurrentRow(*target);
            m_listChan->scrollToItem(m_listChan->item(*target));
        }
        return true;
    }
    if (enter) {
        const int current = m_listChan->currentRow();
        QListWidgetItem *item = current >= 0 ? m_listChan->item(current) : nullptr;
        if (!item || item->isHidden()) {
            const std::optional<int> target = stepRow(std::nullopt, 1, false);
            item = target ? m_listChan->item(*target) : nullptr;
        }
        if (item) {
            m_listChan->setCurrentItem(item);
            onChannelClicked(item);
        }
        return true;
    }
    if (key == Qt::Key_Escape) {
        if (!m_edFilter->text().isEmpty()) {
            m_edFilter->clear();
            applyChannelFilter();
        } else {
            m_listChan->setFocus();
        }
        return true;
    }
    return false;
}

void MainWindow::zap(int delta)
{
    // The previous or next channel among the rows the filter shows, based on the channel actually playing, as the list cursor can drift. It wraps around.
    if (m_channels.isEmpty())
        return;
    const std::optional<qint64> playing = playingLiveId();
    std::optional<int> row = playing ? rowForStreamId(*playing) : std::nullopt;
    if (!row)
        row = m_listChan->currentRow();
    const std::optional<int> target = stepRow(row, delta, true);
    if (!target || *target < 0 || *target >= m_channels.size())
        return;
    m_listChan->setCurrentRow(*target);
    m_listChan->scrollToItem(m_listChan->item(*target));
    playStream(m_channels.at(*target));
}

// -------------------------------------------------------------------------- EPG on the rows --- //
QList<int> MainWindow::visibleRows(int margin) const
{
    // The rows on screen, plus margin rows either side, skipping rows the filter hides. Bounded by what one viewport can show, never "to the end of the list".
    const int count = m_listChan->count();
    if (count == 0 || !m_listChan->isVisible())
        return {};
    const QModelIndex top = m_listChan->indexAt(QPoint(1, 1));
    const int perPage = m_listChan->viewport()->height() / kRowPitch + 2;
    QList<int> out;
    if (!m_filterRows) {
        const int start = top.isValid() ? top.row() : 0;
        for (int row = qMax(0, start - margin); row < qMin(count, start + perPage + margin); ++row)
            out.append(row);
        return out;
    }
    const QList<int> &shown = *m_filterRows;
    if (shown.isEmpty())
        return {};
    const int pos = top.isValid() ? static_cast<int>(std::lower_bound(shown.begin(), shown.end(), top.row()) - shown.begin()) : 0;
    return shown.mid(qMax(0, pos - margin), pos + perPage + margin - qMax(0, pos - margin));
}

void MainWindow::scheduleVisibleRefresh()
{
    m_visibleTimer.start();
}

// Fills the rows near the viewport: the programme line, read-only metadata that never opens a stream, and the logo. Cached answers apply immediately; misses replace
// the pending EPG queue, so rows scrolled past are dropped, and pumpEpg fetches a few at a time.
void MainWindow::loadVisibleEpg()
{
    const QList<int> rows = visibleRows(ROW_PREFETCH);
    if (rows.isEmpty()) {
        m_epgQueue.clear();
        return;
    }
    const double now = nowSeconds();
    QList<qint64> need;
    for (const int row : rows) {
        if (row >= m_channels.size())
            break;
        const Stream &stream = m_channels.at(row);
        QListWidgetItem *item = m_listChan->item(row);
        const auto entry = m_epgCache->constFind(stream.id);
        if (entry != m_epgCache->constEnd()) {
            const QVariant wanted = entry->info ? QVariant::fromValue(*entry->info) : QVariant();
            const QVariant have = item->data(kRoleEpg);
            const bool same = have.isValid() == wanted.isValid()
                && (!have.isValid() || (have.value<EpgLine>().start == entry->info->start && have.value<EpgLine>().stop == entry->info->stop && have.value<EpgLine>().nextTitle == entry->info->nextTitle));
            if (!same)
                item->setData(kRoleEpg, wanted);
            const QString title = entry->title.value_or(QString());
            const QVariant programme = item->data(kRoleProgram);
            if (!programme.isValid() || programme.toString() != title)
                item->setData(kRoleProgram, title);
        }
        if ((entry == m_epgCache->constEnd() || entry->until <= now) && !m_epgFetching.contains(stream.id))
            need.append(stream.id);
        if (!stream.icon.isEmpty() && !m_iconIndex.contains(stream.icon))
            loadRowLogo(stream.icon);
    }
    m_epgQueue = need;
    pumpEpg();
}

void MainWindow::pumpEpg()
{
    const int epoch = m_epgEpoch;
    const std::shared_ptr<xtream::XtreamClient> client = m_client;
    while (!m_epgQueue.isEmpty() && m_epgFetching.size() < EPG_MAX_INFLIGHT) {
        const qint64 id = m_epgQueue.takeFirst();
        if (m_epgFetching.contains(id))
            continue;
        m_epgFetching.insert(id);
        workers::runAsync(
            this, [client, id] { return client->getShortEpg(id, 3); }, [this, id, epoch](const QJsonArray &listings) { onRowEpg(id, epoch, listings); },
            [this, id, epoch](const std::exception_ptr &) { onRowEpg(id, epoch, {}); });
    }
}

void MainWindow::onRowEpg(qint64 id, int epoch, const QJsonArray &listings)
{
    if (epoch != m_epgEpoch)
        return;  // an answer from the previous profile's provider
    m_epgFetching.remove(id);
    // The show on air now: its title, when it stops, and its EPG line. Failures and empty answers are cached too, for EPG_EMPTY_TTL: some providers have no EPG for many
    // channels, and re-asking on every scroll would hammer them. An empty title leaves the line blank.
    EpgEntry entry;
    const double now = nowSeconds();
    entry.until = now + EPG_EMPTY_TTL;
    const QList<EpgRow> rows = epgRows(listings);
    for (qsizetype i = 0; i < rows.size(); ++i) {
        const EpgRow &row = rows.at(i);
        if (static_cast<double>(row.start) <= now && now < static_cast<double>(row.stop)) {
            EpgLine line;
            line.start = row.start;
            line.stop = row.stop;
            if (i + 1 < rows.size()) {
                line.nextTitle = textfmt::cleanName(rows.at(i + 1).title);
                line.nextStart = rows.at(i + 1).start;
            }
            const QString title = textfmt::cleanName(row.title);
            if (!title.isEmpty())
                entry.title = title;
            entry.until = static_cast<double>(row.stop);
            entry.info = line;
            break;
        }
    }
    m_epgCache->insert(id, entry);
    const std::optional<int> row = rowForStreamId(id);
    if (row) {
        if (QListWidgetItem *item = m_listChan->item(*row)) {
            item->setData(kRoleEpg, entry.info ? QVariant::fromValue(*entry.info) : QVariant());
            item->setData(kRoleProgram, entry.title.value_or(QString()));
        }
    }
    pumpEpg();
}

// --------------------------------------------------------------------------------- profiles --- //
QString MainWindow::profileName() const
{
    return m_activeProfile ? m_activeProfile->name : m_config->state.activeProfile;
}

void MainWindow::updateTitle()
{
    const QString name = profileName();
    setWindowTitle(name.isEmpty() ? QStringLiteral("IPTV Player") : QStringLiteral("IPTV Player — ") + name);
    if (m_titlebar)
        m_titlebar->setProfile(name);
}

void MainWindow::switchProfile(const config::Profile &profile, std::function<void()> onApplied)
{
    if (m_activeProfile && profile.name == m_activeProfile->name) {
        if (onApplied)
            onApplied();
        return;
    }
    setStatus(QStringLiteral("Switching to %1…").arg(profile.name));
    notify(QStringLiteral("Switching to %1…").arg(cleanOr(profile.name)), 20000, QStringLiteral("spinner"));
    auto client = std::make_shared<xtream::XtreamClient>(profile.host, profile.username, profile.password);
    const int seq = ++m_switchSeq;
    workers::runAsync(
        this, [client] { return client->authenticate(); },
        [this, seq, client, profile, onApplied = std::move(onApplied)](const QJsonObject &info) {
            if (seq != m_switchSeq) {  // a newer switch was requested meanwhile
                closeClientLater(client);
                return;
            }
            applyProfile(profile, client, info);
            if (onApplied)
                onApplied();
        },
        [this, seq, client, profile](const std::exception_ptr &error) {
            closeClientLater(client);
            if (seq == m_switchSeq)
                onSwitchError(profile, error);
        });
}

void MainWindow::onSwitchError(const config::Profile &profile, const std::exception_ptr &error)
{
    const auto [headline, detail] = xtream::errorSummary(error);
    qCWarning(lcMain).noquote() << QStringLiteral("Profile switch to '%1' failed: %2").arg(profile.name, headline);
    setStatus(QStringLiteral("Couldn't switch to %1").arg(profile.name));
    m_notice->hide();
    dialogs::message(this, headline, QStringLiteral("Couldn't switch to '%1'.\n\n%2").arg(profile.name, detail), QStringLiteral("error"));
    refreshHome();  // restores the highlight on the active profile
}

void MainWindow::closeClientLater(const std::shared_ptr<xtream::XtreamClient> &client)
{
    // Closes a discarded client once its in-flight calls had time to end. Their answers are dropped by the profile generation anyway.
    if (!client || client == m_client)
        return;
    QTimer::singleShot(15000, qApp, [client] { client->close(); });
}

void MainWindow::invalidateProviderState()
{
    // Everything scoped to the previous account or login goes: in-flight answers, cached catalogues, the channel list and its caches, the search index.
    ++m_profileGen;
    m_catalogCache->clear();
    m_hlsFallbackIds.clear();  // stream ids are per provider
    m_searchIndex.reset();     // re-fetched lazily for the new account
    m_searchIndexGen.reset();
    m_guideWaiting = false;
    m_pendingRestoreCat.reset();
    m_pendingRestoreStream.reset();
    workers::clearImageQueue();  // queued logos belong to the old provider
    resetChannelList();
    ++m_channelGeneration;  // invalidates any in-flight stream fetches
    setMultiScreen(false);  // the second screen's channel belongs to the old account
    m_videoContainer->osd->setChannelName({});
}

// Makes the profile active: swaps the client, reloads favorites and categories. resumeLast, for adoptFixedProfile, keeps resuming the last channel and category, and skips
// the "Switched to" notice.
void MainWindow::applyProfile(const config::Profile &profile, std::shared_ptr<xtream::XtreamClient> client, const std::optional<QJsonObject> &userInfo, bool resumeLast)
{
    flushRecent();  // a pending history write belongs to the profile being left
    m_controller->stop();  // the previous account's stream
    const std::shared_ptr<xtream::XtreamClient> oldClient = m_client;
    m_activeProfile = profile;
    m_client = std::move(client);
    closeClientLater(oldClient);
    m_userInfo = userInfo;
    m_config->xtream.host = profile.host;
    m_config->xtream.username = profile.username;
    m_config->xtream.password = profile.password;
    m_config->state.activeProfile = profile.name;
    if (!resumeLast) {
        m_config->state.lastCategoryId.clear();
        m_config->state.lastStreamId = 0;
    }
    m_favorites = loadFavoriteStreams(profile.name);
    m_favIds.clear();
    for (const Stream &stream : std::as_const(m_favorites))
        m_favIds.insert(stream.id);
    loadRecent(profile.name);
    invalidateProviderState();
    if (resumeLast) {
        if (!m_config->state.lastCategoryId.isEmpty())
            m_pendingRestoreCat = m_config->state.lastCategoryId;
        if (m_config->state.lastStreamId != 0)
            m_pendingRestoreStream = m_config->state.lastStreamId;
    }
    updateTitle();
    refreshHome();
    loadCategories();
    // Last, so a failed write can't leave a half-switched profile.
    flushConfig();
    if (!resumeLast) {
        setStatus(QStringLiteral("Switched to %1").arg(profile.name));
        notify(QStringLiteral("Switched to %1").arg(cleanOr(profile.name)));
    }
}

void MainWindow::addProfile()
{
    ProfileDialog dialog(this, std::nullopt, QStringLiteral("Add IPTV profile"));
    if (dialog.exec() != QDialog::Accepted)
        return;
    config::Profile added = *dialog.profile();
    QStringList existing;
    for (const config::Profile &p : std::as_const(m_profiles))
        existing << p.name;
    added.name = startup::uniqueProfileName(added.name, existing);
    m_profiles.append(added);
    if (!config::saveProfiles(m_profiles))
        warnSaveFailed();
    ++m_switchSeq;  // supersedes any switch still signing in
    applyProfile(added, std::make_shared<xtream::XtreamClient>(added.host, added.username, added.password), dialog.userInfo());  // already validated
}

void MainWindow::editProfile(const config::Profile &profile)
{
    // Edits a saved playlist's nickname, host, username or password.
    qsizetype index = -1;
    for (qsizetype i = 0; i < m_profiles.size() && index < 0; ++i)
        if (m_profiles.at(i).name == profile.name)
            index = i;
    if (index < 0)
        return;
    ProfileDialog dialog(this, profile, QStringLiteral("Edit '%1'").arg(profile.name));
    if (dialog.exec() != QDialog::Accepted)
        return;
    config::Profile updated = *dialog.profile();  // validated, host normalized
    const QString oldName = profile.name;
    // Nicknames stay unique across the other profiles.
    QStringList others;
    for (qsizetype i = 0; i < m_profiles.size(); ++i)
        if (i != index)
            others << m_profiles.at(i).name;
    updated.name = startup::uniqueProfileName(updated.name, others);
    const bool renamed = updated.name != oldName;
    const bool credsChanged = updated.host != profile.host || updated.username != profile.username || updated.password != profile.password;
    const bool isActive = oldName == profileName();
    if (isActive)
        flushRecent();  // a pending history write goes out under the old nickname before any rename
    const QList<config::Profile> oldProfiles = m_profiles;
    m_profiles[index] = updated;
    // profiles.json first: only once the new nickname is saved may the data stored by nickname move to it.
    if (!config::saveProfiles(m_profiles)) {
        m_profiles = oldProfiles;
        dialogs::message(this, QStringLiteral("Couldn't save playlist"), QStringLiteral("The changes couldn't be written to disk, so nothing was changed.\nCheck that %APPDATA%\\IPTVPlayer is writable."),
                         QStringLiteral("error"));
        return;
    }
    if (renamed && !config::renameProfileData(oldName, updated.name))
        warnSaveFailed();
    if (isActive) {
        m_activeProfile = updated;
        m_config->state.activeProfile = updated.name;
        if (dialog.userInfo())
            m_userInfo = dialog.userInfo();
        m_config->xtream.host = updated.host;
        m_config->xtream.username = updated.username;
        m_config->xtream.password = updated.password;
        // Favorites and history may have moved to the new nickname.
        m_favorites = loadFavoriteStreams(profileName());
        m_favIds.clear();
        for (const Stream &stream : std::as_const(m_favorites))
            m_favIds.insert(stream.id);
        loadRecent(profileName());
        updateTitle();
        if (credsChanged) {
            // A different account or login: drop the old stream and reload.
            const std::shared_ptr<xtream::XtreamClient> oldClient = m_client;
            m_client = std::make_shared<xtream::XtreamClient>(updated.host, updated.username, updated.password);
            closeClientLater(oldClient);
            m_controller->stop();
            m_config->state.lastStreamId = 0;
            m_config->state.lastCategoryId.clear();
            invalidateProviderState();
            loadCategories();
        }
        flushConfig();
    }
    refreshHome();
    setStatus(QStringLiteral("Saved '%1'").arg(updated.name));
    notify(QStringLiteral("Saved “%1”").arg(cleanOr(updated.name)));
}

void MainWindow::deleteProfile(const config::Profile &profile)
{
    // Deletes any saved playlist from Home's right-click menu. The active one goes through removeCurrentProfile, as it must switch first; any other is just dropped, with no
    // sign-in needed, so a broken one can go.
    if (m_activeProfile && profile.name == m_activeProfile->name && profile.host == m_activeProfile->host) {
        if (m_profiles.size() <= 1) {
            dialogs::message(this, QStringLiteral("Can't delete playlist"), QStringLiteral("This is your only playlist. Add another one before deleting it,\nor right-click it and choose Edit to fix its account info."),
                             QStringLiteral("info"));
            return;
        }
        removeCurrentProfile();
        return;
    }
    if (!dialogs::confirm(this, QStringLiteral("Delete playlist"), QStringLiteral("Delete '%1' from this PC?\nIts favorites and history go with it.").arg(profile.name), QStringLiteral("Delete"), QStringLiteral("Cancel"), true))
        return;
    QList<config::Profile> remaining;
    for (const config::Profile &p : std::as_const(m_profiles))
        if (!(p.name == profile.name && p.host == profile.host))
            remaining.append(p);
    if (!config::saveProfiles(remaining)) {
        dialogs::message(this, QStringLiteral("Couldn't delete playlist"), QStringLiteral("The playlist list couldn't be written to disk, so nothing was removed.\nCheck that %APPDATA%\\IPTVPlayer is writable."),
                         QStringLiteral("error"));
        return;
    }
    m_profiles = remaining;
    if (!config::deleteProfileData(profile.name))
        warnSaveFailed();
    refreshHome();
    notify(QStringLiteral("Deleted “%1”").arg(cleanOr(profile.name)));
}

void MainWindow::removeCurrentProfile()
{
    if (m_profiles.size() <= 1 || !m_activeProfile)
        return;
    const config::Profile current = *m_activeProfile;
    if (!dialogs::confirm(this, QStringLiteral("Remove playlist"), QStringLiteral("Remove '%1' from this PC?\nIts favorites and history go with it.").arg(current.name), QStringLiteral("Remove"), QStringLiteral("Cancel"), true))
        return;
    config::Profile next;
    for (const config::Profile &p : std::as_const(m_profiles)) {
        if (!(p.name == current.name && p.host == current.host)) {
            next = p;
            break;
        }
    }
    auto client = std::make_shared<xtream::XtreamClient>(next.host, next.username, next.password);
    const int seq = ++m_switchSeq;
    notify(QStringLiteral("Switching to %1…").arg(cleanOr(next.name)), 20000, QStringLiteral("spinner"));
    // Validates the target before removing, so a failure leaves everything untouched.
    workers::runAsync(
        this, [client] { return client->authenticate(); },
        [this, seq, client, current, next](const QJsonObject &info) {
            if (seq != m_switchSeq) {
                closeClientLater(client);
                return;
            }
            QList<config::Profile> remaining;
            for (const config::Profile &p : std::as_const(m_profiles))
                if (!(p.name == current.name && p.host == current.host))
                    remaining.append(p);
            if (!config::saveProfiles(remaining)) {
                closeClientLater(client);
                m_notice->hide();
                dialogs::message(this, QStringLiteral("Couldn't remove playlist"), QStringLiteral("The playlist list couldn't be written to disk, so nothing was removed.\nCheck that %APPDATA%\\IPTVPlayer is writable."),
                                 QStringLiteral("error"));
                return;
            }
            m_profiles = remaining;
            applyProfile(next, client, info);
            // Its favorites and history go with it: a new playlist given the same nickname must not inherit them.
            if (!config::deleteProfileData(current.name))
                warnSaveFailed();
            setStatus(QStringLiteral("Removed '%1', now on '%2'").arg(current.name, next.name));
            notify(QStringLiteral("Removed “%1” — now on “%2”").arg(cleanOr(current.name), cleanOr(next.name)));
        },
        [this, seq, client, next](const std::exception_ptr &error) {
            closeClientLater(client);
            if (seq == m_switchSeq)
                onSwitchError(next, error);
        });
}

// ---------------------------------------------------------------------- notices and controller --- //
void MainWindow::setStatus(const QString &message)
{
    // A log tap for status lines. What the user sees is routed elsewhere: playback states to the video's status panel, list states to the channel column, brief notices to notify.
    qCDebug(lcMain).noquote() << message;
}

void MainWindow::notify(const QString &text, int msec, const QString &icon)
{
    // A brief notice: the video's toast while the player's on screen, else a floating window-level notice over the current page.
    // Beside a second screen the video is too small for it, so there it's the window's too, except full screen.
    if (m_videoContainer->isVisible() && !m_isPip && (!m_screens->isDual() || m_isFullscreen)) {
        m_notice->hide();
        m_videoContainer->toast->flash(text, msec, icon);
        return;
    }
    if (m_isPip || m_isFullscreen)
        return;
    m_notice->flash(text, msec, icon);
}

void MainWindow::placeNotice()
{
    m_notice->reposition();
}

void MainWindow::onControllerState(const QString &message)
{
    // "Loading..." and "Couldn't play..." are already on screen through the video's status and failure panels; the rest, Low Latency and resync-to-live, are one-off notices worth a toast.
    setStatus(message);
    if (message.startsWith(QLatin1String("Loading ")) || message.startsWith(QLatin1String("Couldn't play ")))
        return;
    if (message.startsWith(QLatin1String("Failed to load ")))
        m_videoContainer->clearStatus();
    notify(message, 3500, message.startsWith(QLatin1String("Failed")) ? QStringLiteral("warning") : QStringLiteral("check"));
}

// The stream keeps replaying old video, because the provider's source broke and its server loops what it has, or can't be recovered at all. First fall back to the provider's HLS
// endpoint for this channel, fresh segments on a different server path, and retry once. If HLS is stuck too, offer another copy of the same channel: providers list several, and
// they rarely fail together.
void MainWindow::onStreamUnhealthy(const Stream &stream)
{
    const std::optional<Stream> &current = m_controller->currentStream();
    if (!current || current->id != stream.id)
        return;  // the user already zapped away
    if (m_streamFormat != QLatin1String("m3u8") && !m_hlsFallbackIds.contains(stream.id)) {
        m_hlsFallbackIds.insert(stream.id);
        qCWarning(lcMain).noquote() << QStringLiteral("Stream '%1' (id=%2) unhealthy on .ts — falling back to HLS.").arg(stream.name).arg(stream.id);
        setStatus(QStringLiteral("%1: stream unstable — switching to HLS…").arg(stream.name));
        m_videoContainer->toast->flash(QStringLiteral("Stream stuck — retrying over HLS…"), 4000, QStringLiteral("reload"));
        // Deferred one event-loop turn: this handler can run before the overlay's own watchdog failed slot, and retrying synchronously would let a stale "Channel unavailable" overlay
        // be painted after the fresh load. Deferring lets every failed and unhealthy slot finish first; the retry's channelChanged then hides the overlay.
        QTimer::singleShot(0, this, [this, stream] {
            const std::optional<Stream> &now = m_controller->currentStream();
            if (now && now->id == stream.id)
                playStream(stream);
        });
        return;
    }
    // Deferred for the same reason: this panel must land after the overlay's own "Channel unavailable".
    QTimer::singleShot(0, this, [this, stream] { offerBackupFeed(stream); });
}

QList<Stream> MainWindow::backupFeeds(const Stream &stream) const
{
    // Other copies of the channel, with the same feedKey, from the full channel index when it's loaded, else the current list: provider order, never ones already found stuck this session.
    const QString key = feedKey(stream.name);
    if (key.isEmpty())
        return {};
    const QList<Stream> &pool = m_searchIndex && !m_searchIndex->isEmpty() ? *m_searchIndex : m_channels;
    QSet<qint64> seen;
    QList<Stream> found;
    for (const Stream &candidate : pool) {
        if (candidate.id == stream.id || seen.contains(candidate.id) || m_stuckFeedIds.contains(candidate.id) || candidate.kind != QLatin1String("live"))
            continue;
        if (feedKey(candidate.name) == key) {
            seen.insert(candidate.id);
            found.append(candidate);
        }
    }
    return found;
}

void MainWindow::offerBackupFeed(const Stream &stream)
{
    const std::optional<Stream> &current = m_controller->currentStream();
    if (!current || current->id != stream.id)
        return;
    m_stuckFeedIds.insert(stream.id);
    const bool looping = !m_controller->watchdog()->gaveUp();
    const QString name = cleanOr(stream.name);
    const QString title = looping ? QStringLiteral("This feed is stuck replaying") : QStringLiteral("Channel unavailable");
    const QList<Stream> backups = backupFeeds(stream);
    ReconnectOverlay *overlay = m_videoContainer->reconnect;
    if (backups.isEmpty()) {
        qCWarning(lcMain).noquote() << QStringLiteral("Stream '%1' (id=%2) stuck; no other copy of the channel found.").arg(stream.name).arg(stream.id);
        overlay->showFailed(title, looping ? std::optional<QString>(QStringLiteral("The provider keeps sending the same few seconds of video. Try again in a few minutes, or pick another channel.")) : std::nullopt);
        return;
    }
    const Stream backup = backups.first();
    const QString other = cleanOr(backup.name);
    qCWarning(lcMain).noquote() << QStringLiteral("Stream '%1' (id=%2) stuck — offering backup feed '%3' (id=%4).").arg(stream.name).arg(stream.id).arg(backup.name).arg(backup.id);
    // The design's offer: the other copy as the first key, Retry beside it.
    overlay->showFailed(title, looping ? QStringLiteral("The provider keeps sending the same few seconds of video.") : QStringLiteral("%1 isn’t responding.").arg(name),
                        QStringLiteral("Watch %1 backup").arg(other), [this, backup] { switchToBackup(backup); }, QStringLiteral("play"));
}

void MainWindow::switchToBackup(const Stream &backup)
{
    playStream(backup);
    if (const std::optional<int> row = rowForStreamId(backup.id))
        m_listChan->setCurrentRow(*row);
    m_videoContainer->toast->flash(QStringLiteral("Switched to %1").arg(cleanOr(backup.name)), 3000, QStringLiteral("check"));
}

void MainWindow::checkForUpdates(bool silent)
{
    if (!silent)
        setStatus(QStringLiteral("Checking for updates…"));
    workers::runAsync(
        this, [] { return updater::checkForUpdate(); },
        [this, silent](const std::optional<updater::UpdateInfo> &info) {
            if (!info) {
                if (!silent)
                    dialogs::message(this, QStringLiteral("You're up to date"), QStringLiteral("IPTV Player v%1 is the latest version.").arg(updater::currentVersion()));
                return;
            }
            if (m_updateDialog) {
                m_updateDialog->close();  // cancels its download, if any
                m_updateDialog->deleteLater();
            }
            m_updateDialog = new UpdateDialog(*info, this);
            perf_trace::hide(m_updateDialog);
            m_updateDialog->show();
        },
        [this, silent](const std::exception_ptr &error) {
            QString text;
            try {
                std::rethrow_exception(error);
            } catch (const std::exception &e) {
                text = QString::fromUtf8(e.what());
            } catch (...) {
            }
            qCWarning(lcMain).noquote() << "Update check failed:" << text;
            if (!silent)
                dialogs::message(this, QStringLiteral("Update check failed"), QStringLiteral("Couldn't check for updates:\n%1").arg(text), QStringLiteral("warning"));
        });
}

void MainWindow::onHwdecOk(const QString &name)
{
    // The decoder state lives in Settings' pill.
    m_decoderText = name + QStringLiteral(" (HW)");
    m_decoderHw = true;
    m_home->setDecoder(m_decoderText, true);
}

void MainWindow::onHwdecWarning(const QString &message)
{
    m_decoderText = QStringLiteral("Software");
    m_decoderHw = false;
    m_home->setDecoder(m_decoderText, false);
    qCWarning(lcMain).noquote() << message;
}

void MainWindow::setStreamFormat(const QString &format)
{
    const QString fmt = format == QLatin1String("m3u8") ? format : QStringLiteral("ts");
    const bool changed = fmt != m_streamFormat;
    m_streamFormat = fmt;
    m_config->player.streamFormat = fmt;
    if (changed)
        queueConfigSave();
    // Keep the two controls, the gear menu and Home's checkbox, in sync.
    if (m_actHls) {
        const QSignalBlocker block(m_actHls);
        m_actHls->setChecked(fmt == QLatin1String("m3u8"));
    }
    m_home->setFormat(fmt);
    if (changed && m_controller->currentStream())
        playStream(*m_controller->currentStream());
}

void MainWindow::showAccount()
{
    const QJsonObject info = m_userInfo.value_or(QJsonObject());
    const QJsonObject user = info[QLatin1String("user_info")].isObject() ? info[QLatin1String("user_info")].toObject() : info;
    const auto value = [&user](const char *key) {
        const QJsonValue v = user[QLatin1String(key)];
        if (v.isNull() || v.isUndefined() || (v.isString() && v.toString().isEmpty()))
            return QStringLiteral("—");
        return jsonutil::str(v);
    };
    const QJsonValue trial = user[QLatin1String("is_trial")];
    const QString trialText = jsonutil::str(trial);
    QList<std::pair<QString, QString>> rows = {
        {QStringLiteral("Expires"), user.isEmpty() ? QStringLiteral("—") : formatExpiry(user[QLatin1String("exp_date")])},
        {QStringLiteral("Connections"), QStringLiteral("%1 / %2 in use").arg(value("active_cons"), value("max_connections"))},
        {QStringLiteral("Trial"), trialText == QLatin1String("1") || trialText == QLatin1String("true") || trialText == QLatin1String("True") ? QStringLiteral("Yes") : (trial.isNull() || trial.isUndefined() ? QStringLiteral("—") : QStringLiteral("No"))},
        {QStringLiteral("Server"), m_client->displayHost().isEmpty() ? QStringLiteral("—") : m_client->displayHost()},
    };
    // Days left, under Expires: gold within three weeks, red once it has ended.
    QString daysTone;
    if (const std::optional<int> days = user.isEmpty() ? std::nullopt : expiry::daysLeft(user[QLatin1String("exp_date")])) {
        rows.insert(1, {QStringLiteral("Days left"), QString::number(std::max(0, *days))});
        daysTone = *days < 0 ? QStringLiteral("bad") : *days <= expiry::WARN_DAYS ? QStringLiteral("warn") : QString();
    }
    const QString name = profileName();
    dialogs::AccountDialog dialog(this, name.isEmpty() ? QStringLiteral("—") : name, jsonutil::truthy(user[QLatin1String("status")]) ? jsonutil::str(user[QLatin1String("status")]) : QString(), rows,
                                  {{QStringLiteral("Days left"), daysTone}});
    dialog.exec();
}

void MainWindow::showHotkeys()
{
    dialogs::HotkeysDialog dialog(this);
    dialog.exec();
}

// --------------------------------------------------------------------------- frameless chrome --- //
bool MainWindow::osMaximized() const
{
    return windowState() & Qt::WindowMaximized;
}

void MainWindow::toggleMaximize()
{
    if (osMaximized()) {
        // Maximized by the OS, Win+Up, a snap or the taskbar menu: let it restore. changeEvent re-syncs the chrome.
        showNormal();
        return;
    }
    if (m_isWinMaximized) {
        m_isWinMaximized = false;
        m_titlebar->setMaximized(false);
        if (m_preMaximizeGeometry)
            setGeometry(clampedToScreen(*m_preMaximizeGeometry));
        layoutEdgeGrips();
    } else {
        m_preMaximizeGeometry = geometry();
        enterMaximized();
    }
}

QRect MainWindow::clampedToScreen(const QRect &rect) const
{
    // Moved or shrunk onto a connected screen: the monitor it was saved on may have been unplugged since.
    QScreen *found = QApplication::screenAt(rect.center());
    if (!found)
        found = screen();
    if (!found)
        found = QApplication::primaryScreen();
    if (!found)
        return rect;
    const QRect avail = found->availableGeometry();
    const int w = qMin(rect.width(), avail.width());
    const int h = qMin(rect.height(), avail.height());
    return QRect(qMin(qMax(rect.x(), avail.left()), avail.right() - w + 1), qMin(qMax(rect.y(), avail.top()), avail.bottom() - h + 1), w, h);
}

void MainWindow::enterMaximized()
{
    QScreen *where = screen() ? screen() : QApplication::primaryScreen();
    if (where)
        setGeometry(where->availableGeometry());
    m_isWinMaximized = true;
    m_titlebar->setMaximized(true);
    layoutEdgeGrips();
}

void MainWindow::changeEvent(QEvent *event)
{
    // Keeps the manual-maximize flag, the title bar glyph and the resize grips in step with a maximize or restore the OS did on its own.
    if (event->type() == QEvent::WindowStateChange && !m_isFullscreen && !m_isPip && m_titlebar) {
        if (osMaximized()) {
            if (!m_isWinMaximized)
                m_preMaximizeGeometry = normalGeometry();
            m_isWinMaximized = true;
        } else if (static_cast<QWindowStateChangeEvent *>(event)->oldState() & Qt::WindowMaximized) {
            m_isWinMaximized = false;
        }
        m_titlebar->setMaximized(m_isWinMaximized);
        layoutEdgeGrips();
    }
    QMainWindow::changeEvent(event);
}

void MainWindow::onTitlebarDrag()
{
    if (m_isWinMaximized && !osMaximized()) {
        // Restore first, keeping the grab point under the cursor, at the same fraction of the title bar, so the window follows it.
        const QPoint cursor = QCursor::pos();
        const double fraction = static_cast<double>(cursor.x() - x()) / qMax(1, width());
        toggleMaximize();
        move(cursor.x() - static_cast<int>(geometry().width() * fraction), cursor.y() - TITLEBAR_H / 2);
    }
    nativeMove();
}

void MainWindow::nativeMove()
{
    // Drags the whole window through the OS's move loop: smooth, and Aero Snap works (syncSnap).
    ReleaseCapture();
    SendMessageW(reinterpret_cast<HWND>(winId()), WM_NCLBUTTONDOWN, HTCAPTION, 0);
}

void MainWindow::syncSnap()
{
    // Dragged to the top, a side or a corner, the window snaps like any other; PiP keeps its own aspect-locked size and fullscreen
    // its screen, so neither snaps.
    frameless::setSnappable(this, snappable());
}

bool MainWindow::nativeEvent(const QByteArray &eventType, void *message, qintptr *result)
{
    if (eventType == "windows_generic_MSG" && frameless::handleMessage(message, result, snappable()))
        return true;
    return QMainWindow::nativeEvent(eventType, message, result);
}

void MainWindow::layoutEdgeGrips()
{
    // The frameless window has no OS-drawn frame to grab for resizing.
    constexpr int t = 6;   // edge thickness
    constexpr int c = 14;  // corner size
    const int w = width();
    const int h = height();
    const int midW = qMax(0, w - 2 * c);
    const int midH = qMax(0, h - 2 * c);
    // The caption buttons own the top-right corner, like native ones: no top strip or corner grip over them, and the right edge starts below the title bar. Throwing the mouse into the
    // corner must hit Close, not start a resize.
    const int topW = qMax(0, w - CAPTION_BTNS_W - c);
    const QHash<QString, QRect> geometries = {
        {QStringLiteral("top"), QRect(c, 0, topW, t)},
        {QStringLiteral("bottom"), QRect(c, h - t, midW, t)},
        {QStringLiteral("left"), QRect(0, c, t, midH)},
        {QStringLiteral("right"), QRect(w - t, TITLEBAR_H, t, qMax(0, h - TITLEBAR_H - c))},
        {QStringLiteral("topleft"), QRect(0, 0, c, c)},
        {QStringLiteral("topright"), QRect(0, 0, 0, 0)},
        {QStringLiteral("bottomleft"), QRect(0, h - c, c, c)},
        {QStringLiteral("bottomright"), QRect(w - c, h - c, c, c)},
    };
    for (auto it = m_edgeGrips.constBegin(); it != m_edgeGrips.constEnd(); ++it) {
        it.value()->setGeometry(geometries.value(it.key()));
        it.value()->raise();
    }
    syncEdgeGrips();
}

void MainWindow::syncEdgeGrips()
{
    // PiP has its own aspect-locked resize handles, and the free-resize window grips would fight with them. And none while a scroll bar glides: a grip over a page, invisible or not,
    // would stop Qt moving the page's pixels.
    const bool visible = !m_isFullscreen && !m_isWinMaximized && !m_isPip && !m_scrolling;
    for (auto it = m_edgeGrips.constBegin(); it != m_edgeGrips.constEnd(); ++it)
        it.value()->setVisible(visible && it.key() != QLatin1String("topright"));
}

void MainWindow::onScrolling(bool scrolling)
{
    m_scrolling = scrolling;
    syncEdgeGrips();
}

void MainWindow::resizeEvent(QResizeEvent *event)
{
    QMainWindow::resizeEvent(event);
    if (!m_titlebar)
        return;  // still being built
    layoutEdgeGrips();
    if (m_notice->isVisible())
        placeNotice();
    fitLiveSplit();
    scheduleVisibleRefresh();  // a taller window may reveal new rows
}

// ------------------------------------------------------------------- fullscreen and PiP --- //
void MainWindow::setFullscreenMode(bool on)
{
    if (on == m_isFullscreen)
        return;
    if (on && m_isPip)
        setPipMode(false);
    if (on)
        m_home->showLive();
    m_isFullscreen = on;
    m_titlebar->setVisible(!on);
    m_netBanner->setVisible(!on && m_netErrorActive);
    m_home->setChromeVisible(!on);
    syncLiveChrome();
    m_videoContainer->setFullscreen(on);
    if (m_container2)
        m_container2->setFullscreen(on);
    layoutEdgeGrips();
    if (on) {
        m_preFsOsMax = osMaximized();
        showFullScreen();
        m_videoContainer->setFocus();
    } else if (m_preFsOsMax) {
        // Back to the OS maximize it came from; showNormal would leave the chrome flagged maximized on a normal window.
        m_preFsOsMax = false;
        showMaximized();
    } else {
        showNormal();
    }
    syncSnap();
}

void MainWindow::setPipMode(bool on)
{
    if (on == m_isPip)
        return;
    if (on && m_isFullscreen)
        setFullscreenMode(false);
    if (on && m_screens->isDual())
        setMultiScreen(false);  // Picture-in-Picture floats one screen: the left one
    if (on)
        m_home->showLive();
    m_isPip = on;
    // PiP has its own aspect-locked resize handles, and the free-resize window grips would fight with them.
    for (auto it = m_edgeGrips.constBegin(); it != m_edgeGrips.constEnd(); ++it)
        it.value()->setVisible(!on);

    if (on) {
        // Remember how to restore, whether the app was maximized included.
        m_prePipMaximized = m_isWinMaximized;
        m_prePipGeometry = normalGeometry();
        m_titlebar->setVisible(false);
        m_netBanner->setVisible(false);
        m_home->setChromeVisible(false);
        syncLiveChrome();
        setWindowFlag(Qt::WindowStaysOnTopHint, true);
        perf_trace::hide(this);
        m_videoContainer->setPip(true);
        // A small 16:9-ish window anchored bottom-right of the screen.
        constexpr int pipWidth = 480;
        const int pipHeight = qMax(1, static_cast<int>(pipWidth / m_videoContainer->pipAspect()));
        QRect target(0, 0, pipWidth, pipHeight);
        if (QScreen *where = screen() ? screen() : QApplication::primaryScreen()) {
            const QRect geo = where->availableGeometry();
            target = QRect(geo.right() - pipWidth - 24, geo.bottom() - pipHeight - 24, pipWidth, pipHeight);
        }
        // Clear the maximized or fullscreen state first, otherwise setGeometry is ignored and the frameless window stays almost full-screen.
        m_isWinMaximized = false;
        setWindowState(Qt::WindowNoState);
        setMinimumSize(PIP_MIN_WINDOW);  // the app window's floor would clamp PiP to 900x580
        show();  // a re-show is required after changing window flags
        setGeometry(target);  // applied after show, so it actually sticks
        m_videoContainer->setFocus();
    } else {
        m_videoContainer->setPip(false);
        setWindowFlag(Qt::WindowStaysOnTopHint, false);
        perf_trace::hide(this);
        m_titlebar->setVisible(true);
        m_netBanner->setVisible(m_netErrorActive);
        m_home->setChromeVisible(true);
        syncLiveChrome();
        setMinimumSize(MIN_WINDOW);
        show();
        if (m_prePipMaximized)
            enterMaximized();
        else if (m_prePipGeometry)
            setGeometry(*m_prePipGeometry);
    }
}

// ----------------------------------------------------------------------------------- hotkeys --- //
// Media hotkeys. Only keys no focused widget consumed reach here, but text fields ignore Up and Down, so text-entry focus opts out of everything except Esc; and media keys only act while the
// player is actually on screen.
void MainWindow::keyPressEvent(QKeyEvent *event)
{
    const int key = event->key();
    if (key == Qt::Key_Escape) {
        if (m_isFullscreen) {
            setFullscreenMode(false);
        } else if (m_isPip) {
            setPipMode(false);
        } else if (m_liveSplit->isVisible()) {
            showCategories();  // the split view goes back to the categories
        } else {
            QMainWindow::keyPressEvent(event);
            return;
        }
        event->accept();
        return;
    }
    QWidget *focus = QApplication::focusWidget();
    const bool typing = qobject_cast<QLineEdit *>(focus) || qobject_cast<QTextEdit *>(focus) || qobject_cast<QPlainTextEdit *>(focus) || qobject_cast<QAbstractSpinBox *>(focus);
    if (typing || !m_videoContainer->isVisible() || (event->modifiers() & (Qt::ControlModifier | Qt::AltModifier))) {
        QMainWindow::keyPressEvent(event);
        return;
    }
    // With two screens the keys act on the selected one. Only the first screen's preferences are saved.
    PlayerController *controller = activeController();
    const bool first = controller == m_controller;
    OsdBar *osd = activeContainer()->osd;
    if (key == Qt::Key_Space) {
        controller->togglePause();
        osd->syncFromController();
        m_watchInfo->syncPlayer();
    } else if (key == Qt::Key_F) {
        setFullscreenMode(!m_isFullscreen);
    } else if (key == Qt::Key_P) {
        setPipMode(!m_isPip);
    } else if (key == Qt::Key_S) {
        setMultiScreen(!m_screens->isDual());
    } else if (key == Qt::Key_M) {
        controller->toggleMute();
        osd->syncFromController();
        m_watchInfo->syncPlayer();
        if (first)
            queueConfigSave();
    } else if (key == Qt::Key_Up || key == Qt::Key_Down) {
        if (first)
            zap(key == Qt::Key_Up ? -1 : 1);
        else
            zapSecond(key == Qt::Key_Up ? -1 : 1);
    } else if (key == Qt::Key_Plus || key == Qt::Key_Equal || key == Qt::Key_Minus) {
        controller->glideVolume(key == Qt::Key_Minus ? -5 : 5);  // through every level: volumeGlided shows each
        osd->syncFromController();
        m_watchInfo->syncPlayer();
        if (first)
            queueConfigSave();
    } else {
        QMainWindow::keyPressEvent(event);
        return;
    }
    event->accept();
}

void MainWindow::onNetError(const std::exception_ptr &error)
{
    // errorSummary names the kind of failure, "Connection limit reached" isn't "the server is down", and never carries credentials.
    const QString message = errorText(error);
    setStatus(message);
    qCCritical(lcMain).noquote() << "Network error:" << message;
    showNetBanner(message.size() <= 180 ? message : message.left(177) + QStringLiteral("…"));
}

// --------------------------------------------------------------------------------- gear menu --- //
void MainWindow::syncGearMenu()
{
    const std::optional<Stream> &current = m_controller->currentStream();
    if (!current) {
        m_gearHeader->set(QStringLiteral("Nothing playing"), QStringLiteral("Pick a channel to start"), {});
    } else {
        const bool numbered = current->num && *current->num != 0;
        m_gearHeader->set(current->name, numbered ? QStringLiteral("Live · CH %1").arg(*current->num) : QStringLiteral("Live channel"),
                          numbered ? QString::number(*current->num) : textfmt::initials(current->name.isEmpty() ? QStringLiteral("?") : current->name, 2));
    }
    m_actReload->setEnabled(current.has_value());
    m_actGearFav->setVisible(current.has_value());
    if (current) {
        const bool fav = m_favIds.contains(current->id);
        m_actGearFav->setText(fav ? QStringLiteral("Remove from Favorites") : QStringLiteral("Add to Favorites"));
        m_actGearFav->setIcon(ambient::qicon(fav ? QStringLiteral("favorite_on") : QStringLiteral("favorite"), 18));
    }
    fillTrackMenu(m_audioMenu, m_controller->audioTracks(), {}, true);
    fillTrackMenu(m_subMenu, m_controller->subtitleTracks(), QStringLiteral("Off"), false);
    m_gearTrackSep->setVisible(m_audioMenu->menuAction()->isVisible() || m_subMenu->menuAction()->isVisible());
}

void MainWindow::gearToggleFavorite()
{
    if (m_controller->currentStream())
        toggleFavorite(*m_controller->currentStream());
}

void MainWindow::fillTrackMenu(QMenu *menu, const QList<TrackInfo> &tracks, const QString &offLabel, bool audio)
{
    // A checkable track list, with an "Off" entry for subtitles. The menu hides when the file has nothing to choose between.
    menu->clear();
    const bool choosable = tracks.size() > (offLabel.isEmpty() ? 1 : 0);
    menu->menuAction()->setVisible(choosable);
    if (!choosable)
        return;
    if (!offLabel.isEmpty()) {
        QAction *off = menu->addAction(ambient::qicon(QStringLiteral("subtitles"), 18), offLabel);
        off->setCheckable(true);
        off->setChecked(std::none_of(tracks.begin(), tracks.end(), [](const TrackInfo &t) { return t.selected; }));
        connect(off, &QAction::triggered, this, [this] { m_controller->setSubtitleTrack(std::nullopt); });
        menu->addSeparator();
    }
    for (const TrackInfo &track : tracks) {
        QString label = track.title.isEmpty() ? QStringLiteral("Track %1").arg(track.id) : track.title;
        if (track.isDefault)
            label += QStringLiteral("  (default)");
        QAction *action = menu->addAction(ambient::qicon(audio ? QStringLiteral("audio") : QStringLiteral("subtitles"), 18), label);
        action->setCheckable(true);
        action->setChecked(track.selected);
        const qint64 id = track.id;
        if (audio)
            connect(action, &QAction::triggered, this, [this, id] { m_controller->setAudioTrack(id); });
        else
            connect(action, &QAction::triggered, this, [this, id] { m_controller->setSubtitleTrack(id); });
    }
}

// -------------------------------------------------------------------------- startup follow-ups --- //
void MainWindow::playPending()
{
    if (m_playAfterShow)
        playStream(*m_playAfterShow);
}

void MainWindow::afterShow()
{
    // Tune the last channel now rather than once the channel list is in: its history entry has all the player needs, and the list then only selects its row. Not without a completed
    // sign-in: an unreachable provider gets its network banner, not a channel that can't start.
    if (!m_playAfterShow && m_userInfo && !m_userInfo->isEmpty() && m_pendingRestoreStream) {
        for (const Stream &stream : std::as_const(m_recent)) {
            if (stream.id == *m_pendingRestoreStream) {
                m_playAfterShow = stream;
                break;
            }
        }
    }
    if (m_playAfterShow) {
        if (m_videoWidget->hasRenderContext())
            playPending();
        else  // not drawn yet: start as soon as mpv has a video output
            connect(m_videoWidget, &MpvGlWidget::renderReady, this, &MainWindow::playPending, Qt::SingleShotConnection);
    }
    if (m_videoContainer->isVisible())
        m_videoContainer->setFocus();
    else
        setFocus();  // not a sidebar button: Space would toggle it
    // Keep the logo disk cache bounded, once, well after startup.
    image_cache::scheduleTrim();
    const QList<std::pair<QString, QString>> notices = config::takeCorruptNotices();
    if (!notices.isEmpty())
        dialogs::message(this, QStringLiteral("Some saved data couldn't be read"), config::corruptNoticeText(notices), QStringLiteral("warning"));
    warnIfExpiringSoon();
    if (!m_userInfo || m_userInfo->isEmpty()) {
        const std::shared_ptr<xtream::XtreamClient> client = m_client;
        const int gen = m_profileGen;
        workers::runAsync(
            this, [client] { return client->authenticate(); },
            [this, gen](const QJsonObject &info) {
                if (gen == m_profileGen) {
                    m_userInfo = info;
                    refreshHome();
                    warnIfExpiringSoon();
                }
            },
            [](const std::exception_ptr &) {});
    }
}

void MainWindow::closeEvent(QCloseEvent *event)
{
    if (m_closing) {
        QMainWindow::closeEvent(event);
        return;
    }
    m_closing = true;
    // Persist the history, the last channel and the preferences: the debounced writers are flushed, not raced.
    flushRecent();
    const CategoryId category = currentCategoryId();
    if (category && !isPseudoCat(*category))
        m_config->state.lastCategoryId = *category;
    if (m_controller->currentStream())
        m_config->state.lastStreamId = m_controller->currentStream()->id;
    flushConfig();
    m_epgTick.stop();
    m_visibleTimer.stop();
    m_filterTimer.stop();

    // Queued, not started, background jobs would keep the process alive after the window's gone, and with it the single-instance lock.
    workers::clearImageQueue();
    QThreadPool::globalInstance()->clear();
    // Tear down playback cleanly: the render context before mpv.
    m_controller->stop();
    m_videoWidget->shutdown();
    if (m_controller2) {
        m_controller2->stop();
        m_video2->shutdown();
    }
    m_client->close();
    m_iconSession->close();
    QMainWindow::closeEvent(event);
}
