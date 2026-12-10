// Pictures of the widgets and of the real window, compared pixel by pixel with tests/reference by tests/compat/widget_shots.py
// and app_shots.py. The references are the Python app's drawings of the same scenes, text included. Nothing is shown: every window is clipped to
// one pixel, and grab() renders it off screen.
//
//   iptv_bench shots DIR

#include "appclock.h"
#include "config.h"
#include "expiry.h"
#include "player/controller.h"
#include "player/gl_widget.h"
#include "player/mpv_api.h"
#include "ui/dialogs.h"
#include "ui/main_window.h"
#include "ui/epg_guide.h"
#include "ui/home_page.h"
#include "ui/home_page_p.h"
#include "ui/motion.h"
#include "home_probe.h"
#include "ui/icons.h"
#include "ui/login.h"
#include "ui/menus.h"
#include "ui/poster_art.h"
#include "ui/svg_icons.h"
#include "ui/theme.h"
#include "ui/titlebar.h"
#include "ui/update_dialog.h"
#include "ui/ambient.h"
#include <QAction>
#include <QLabel>
#include <QProgressBar>
#include "ui/widgets.h"
#include "updater.h"
#include "xtream/client.h"

#include <QApplication>
#include <QBackingStore>
#include <QDateTime>
#include <QTimeZone>
#include <QDir>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLineEdit>
#include <QListWidget>
#include <QScrollBar>
#include <QStackedWidget>
#include <QTimer>
#include <QWheelEvent>
#include <QHBoxLayout>
#include <QLabel>
#include <QMenu>
#include <QPainter>
#include <QPushButton>
#include <QScrollArea>
#include <QVBoxLayout>

#include <windows.h>

#include <cstdio>

namespace {

QString g_dir;

void settle()
{
    QApplication::processEvents();
    QApplication::processEvents();
}

// Shown for real, so the stylesheet and layouts apply, but clipped to one pixel under every other window.
void showHidden(QWidget *w)
{
    w->setWindowFlags(w->windowFlags() | Qt::Tool | Qt::WindowStaysOnBottomHint | Qt::WindowDoesNotAcceptFocus);
    w->setAttribute(Qt::WA_ShowWithoutActivating, true);
    w->setWindowOpacity(0.0);
    w->show();
    SetWindowRgn(reinterpret_cast<HWND>(w->winId()), CreateRectRgn(0, 0, 1, 1), TRUE);
    settle();
}

void save(QWidget *w, const char *name)
{
    settle();
    w->grab().save(QDir(g_dir).filePath(QString::fromLatin1(name) + QStringLiteral(".png")));
}

// Scene content below must match the reference pictures (tests/reference/widget_shots).
void sceneTitlebar()
{
    QWidget host;
    host.setObjectName(QStringLiteral("Root"));
    host.resize(900, 40);
    auto *col = new QVBoxLayout(&host);
    col->setContentsMargins(0, 0, 0, 0);
    auto *bar = new TitleBar;
    bar->setProfile(QStringLiteral("My playlist"));
    col->addWidget(bar);
    showHidden(&host);
    save(&host, "titlebar");
    bar->setMaximized(true);
    save(&host, "titlebar_maximized");
}

void sceneEmptyStates()
{
    QWidget host;
    host.setObjectName(QStringLiteral("Root"));
    host.resize(640, 460);
    auto *col = new QVBoxLayout(&host);
    auto *state = new EmptyState(QStringLiteral("search"), QStringLiteral("No channels match"), QStringLiteral("Try a shorter search, or look through every category."), QStringLiteral("Clear search"));
    col->addWidget(state);
    EmptyState::Options framed;
    framed.framed = true;
    framed.topMargin = 20;
    col->addWidget(new EmptyState(QStringLiteral("info"), QStringLiteral("Nothing here yet"), QStringLiteral("Channels you watch show up here."), {}, nullptr, framed));
    showHidden(&host);
    save(&host, "empty_states");
}

void sceneMenuHeader()
{
    {
        QMenu menu;
        menu.setMinimumWidth(260);
        addHeader(&menu, QStringLiteral("⭐ A very long channel name that needs cutting short for sure"), QStringLiteral("panel.example.com:8080"), QStringLiteral("123"));
        menu.addAction(ambient::qicon(QStringLiteral("play"), 18), QStringLiteral("Open"));
        menu.addAction(ambient::qicon(QStringLiteral("edit"), 18), QStringLiteral("Edit account info"));
        menu.addSeparator();
        QAction *del = menu.addAction(ambient::qicon(QStringLiteral("delete"), 18, QColor(0xFF, 0x6B, 0x7C)), QStringLiteral("Delete playlist"));
        del->setProperty("danger", true);
        menu.ensurePolished();
        menu.adjustSize();
        save(&menu, "menu");
    }
    {
        // The player's menu: a checked row, a submenu, shortcut caps, the hovered row.
        QMenu menu;
        menu.setMinimumWidth(330);
        addHeader(&menu, QStringLiteral("Arena Sport 2"), QStringLiteral("UK | SPORTS PREMIUM 4K/FHD"), QStringLiteral("102"));
        menu.addAction(ambient::qicon(QStringLiteral("reload"), 18), QStringLiteral("Reload channel"));
        menu.addAction(ambient::qicon(QStringLiteral("favorite"), 18), QStringLiteral("Add to Favorites"));
        QAction *hls = menu.addAction(ambient::qicon(QStringLiteral("filter"), 18), QStringLiteral("Use HLS (.m3u8) stream"));
        hls->setCheckable(true);
        hls->setChecked(true);
        QMenu *audio = menu.addMenu(ambient::qicon(QStringLiteral("audio"), 18), QStringLiteral("Audio track"));
        audio->addAction(QStringLiteral("Track 1"));
        menu.addMenu(ambient::qicon(QStringLiteral("subtitles"), 18), QStringLiteral("Subtitles"))->addAction(QStringLiteral("Off"));
        menu.addSeparator();
        menu.addAction(ambient::qicon(QStringLiteral("pip"), 18), QStringLiteral("Picture-in-Picture\tP"));
        menu.addAction(ambient::qicon(QStringLiteral("fullscreen"), 18), QStringLiteral("Fullscreen\tF"));
        menu.addAction(ambient::qicon(QStringLiteral("hotkeys"), 18), QStringLiteral("Keyboard shortcuts"));
        menu.ensurePolished();
        menu.adjustSize();
        menu.setActiveAction(audio->menuAction());
        save(&menu, "menu_player");
    }
}

template <class Make>
void sceneDialog(const char *name, Make make)
{
    auto *dialog = make();
    dialog->setWindowFlag(Qt::Tool, true);
    showHidden(dialog);
    save(dialog, name);
    delete dialog;
}

void sceneDialogs()
{
    sceneDialog("dialog_info", [] {
        auto *d = new dialogs::CardDialog(nullptr, QStringLiteral("A notice"), QStringLiteral("info"));
        d->addText(QStringLiteral("Something worth knowing, on a couple of lines so that the text has to wrap inside the card."));
        d->addButton(QStringLiteral("OK"), QStringLiteral("ok"), QStringLiteral("primary"), true);
        return d;
    });
    sceneDialog("dialog_warning", [] {
        auto *d = new dialogs::CardDialog(nullptr, QStringLiteral("Subscription problem"), QStringLiteral("warning"));
        d->addText(QStringLiteral("“My playlist” can't play right now"));
        d->addText(QStringLiteral("Your IPTV subscription is expired."))->setObjectName(QStringLiteral("DialogTextDim"));
        d->addButton(QStringLiteral("Edit login…"), QStringLiteral("edit"), QStringLiteral("secondary"));
        d->addButton(QStringLiteral("Continue"), QStringLiteral("continue"), QStringLiteral("primary"), true);
        return d;
    });
    sceneDialog("dialog_danger", [] {
        auto *d = new dialogs::CardDialog(nullptr, QStringLiteral("Delete playlist"), QStringLiteral("danger"));
        d->addText(QStringLiteral("Delete 'My playlist' from this PC?\nIts favorites and history go with it."));
        d->addButton(QStringLiteral("Cancel"), QStringLiteral("cancel"), QStringLiteral("secondary"), true);
        d->addButton(QStringLiteral("Delete"), QStringLiteral("ok"), QStringLiteral("danger"));
        return d;
    });
    sceneDialog("dialog_hotkeys", [] { return new dialogs::HotkeysDialog; });
    sceneDialog("dialog_account", [] {
        return new dialogs::AccountDialog(nullptr, QStringLiteral("My playlist"), QStringLiteral("Active"),
                                          {{QStringLiteral("Expires"), QStringLiteral("5 Nov 2027")}, {QStringLiteral("Connections"), QStringLiteral("0 of 1")}});
    });
    // Twelve days left: the start's warning and the account's gold count.
    const QDateTime now(QDate(2026, 12, 5), QTime(10, 0), QTimeZone::UTC);
    const qint64 ends = QDateTime(QDate(2026, 12, 17), QTime(20, 46), QTimeZone::UTC).toSecsSinceEpoch();
    sceneDialog("dialog_expiring", [&] {
        const expiry::Warning w = *expiry::startWarning(QStringLiteral("My playlist"), ends, now);
        auto *d = new dialogs::CardDialog(nullptr, w.title, QStringLiteral("warning"));
        d->addText(w.text);
        d->addButton(QStringLiteral("OK"), QStringLiteral("ok"), QStringLiteral("primary"), true);
        return d;
    });
    sceneDialog("dialog_account_expiring", [&] {
        return new dialogs::AccountDialog(nullptr, QStringLiteral("My playlist"), QStringLiteral("Active"),
                                          {{QStringLiteral("Expires"), QStringLiteral("17 Dec 2026, 20:46")},
                                           {QStringLiteral("Days left"), QString::number(expiry::daysLeft(ends, now))},
                                           {QStringLiteral("Connections"), QStringLiteral("0 of 1")}},
                                          {{QStringLiteral("Days left"), QStringLiteral("warn")}});
    });
}

void sceneLogin()
{
    {
        ProfileDialog dialog(nullptr, std::nullopt, QStringLiteral("Add your IPTV profile"));
        dialog.setWindowFlag(Qt::Tool, true);
        showHidden(&dialog);
        save(&dialog, "login_empty");
        dialog.reject();
    }
    {
        config::Profile profile;
        profile.name = QStringLiteral("My playlist");
        profile.host = QStringLiteral("http://panel.example.com:8080");
        profile.username = QStringLiteral("someone");
        profile.password = QStringLiteral("secret");
        ProfileDialog dialog(nullptr, profile, QStringLiteral("Fix profile"), QStringLiteral("Couldn't sign in to “My playlist”. Check the details below."));
        dialog.setWindowFlag(Qt::Tool, true);
        showHidden(&dialog);
        dialog.showError(std::make_exception_ptr(xtream::AuthError(QStringLiteral("The provider rejected the username or password."))));
        save(&dialog, "login_error");
        dialog.reject();
    }
}

void sceneUpdate()
{
    updater::UpdateInfo info;
    info.version = QStringLiteral("9.9.9");
    info.notes = QStringLiteral("## What's new\n\n- **Faster** startup\n- A `small` fix\n\nMore [here](https://example.com).");
    info.pageUrl = QStringLiteral("https://github.com/example/releases");
    UpdateDialog dialog(info);
    dialog.setWindowFlag(Qt::Tool, true);
    showHidden(&dialog);
    save(&dialog, "update");
    // Downloading: what the dialog shows part-way (set by hand; nothing is fetched).
    dialog.btnUpdate->setEnabled(false);
    dialog.btnGithub->setEnabled(false);
    dialog.btnLater->setText(QStringLiteral("Cancel download"));
    dialog.progress->setRange(0, 100);
    dialog.progress->setValue(42);
    dialog.progress->show();
    dialog.status->setText(QStringLiteral("Downloading…  42%   (7.4 of 17.5 MB)"));
    dialog.status->show();
    dialog.adjustSize();
    save(&dialog, "update_downloading");
    dialog.reject();
}

void sceneSplash()
{
    ConnectingSplash splash(QStringLiteral("My playlist"), QStringLiteral("panel.example.com:8080"));
    showHidden(&splash);
    splash.adjustSize();
    save(&splash, "splash");
    // After a few seconds: the key to start without waiting.
    splash.findChild<QWidget *>(QStringLiteral("SplashSkipRow"))->show();
    splash.adjustSize();
    save(&splash, "splash_skip");
    splash.dismiss();
}

void sceneRail()
{
    QWidget host;
    host.setObjectName(QStringLiteral("Root"));
    host.resize(800, 200);
    auto *col = new QVBoxLayout(&host);
    auto *rail = new QScrollArea;
    rail->setFrameShape(QFrame::NoFrame);
    auto *content = new SolidContent(theme::APP_BG);
    auto *row = new QHBoxLayout(content);
    for (int i = 0; i < 12; ++i) {
        auto *card = new QLabel(QStringLiteral("Card %1").arg(i));
        card->setFixedSize(200, 150);
        card->setAlignment(Qt::AlignCenter);
        row->addWidget(card);
    }
    rail->setWidget(content);
    attachRowPaddles(rail, 208);
    col->addWidget(rail);
    showHidden(&host);
    save(&host, "rail");
}

void sceneCardShadow()
{
    QWidget host;
    host.setObjectName(QStringLiteral("Root"));
    host.resize(520, 300);
    auto *col = new QVBoxLayout(&host);
    col->setContentsMargins(60, 60, 60, 60);
    auto *card = new QFrame;
    card->setObjectName(QStringLiteral("DialogCard"));
    theme::addShadow(card, 40, 14, 150, 14);
    col->addWidget(card);
    showHidden(&host);
    save(&host, "shadow");
}

QImage canvas(int w, int h)
{
    QImage image(w, h, QImage::Format_ARGB32_Premultiplied);
    image.fill(QColor(theme::APP_BG));
    return image;
}

void sceneArt()
{
    const char *const names[] = {"Sky Sports", "beIN 1 4K", "MBC Drama", "Al Jazeera", "Discovery HD", "Cartoon Network", "National Geo", "TF1", "⭐ VIP", "BBC One", "RTL Crime", "ZEE TV"};
    QImage sheet = canvas(6 * 180, 2 * 250);
    {
        QPainter p(&sheet);
        int i = 0;
        for (const char *name : names) {
            poster_art::paintPosterArt(&p, QRectF(5 + (i % 6) * 180, 5 + (i / 6) * 250, 170, 240), QString::fromUtf8(name));
            ++i;
        }
    }
    sheet.save(QDir(g_dir).filePath(QStringLiteral("posters.png")));

    QImage tiles = canvas(6 * 60, 2 * 60);
    {
        QPainter p(&tiles);
        int i = 0;
        for (const char *name : names) {
            p.drawPixmap(5 + (i % 6) * 60, 5 + (i / 6) * 60, icons::placeholderPixmap(QString::fromUtf8(name), QSize(50, 50), 12, 16));
            ++i;
        }
    }
    tiles.save(QDir(g_dir).filePath(QStringLiteral("placeholders.png")));

    QImage glyphs = canvas(12 * 30, 6 * 30);
    {
        QPainter p(&glyphs);
        const char *const kinds[] = {"home", "live", "star", "star_fill", "search", "settings", "guide", "clock", "tag", "globe", "user", "lock", "menu", "chevron", "chevron_left", "caret", "funnel", "shield",
                                     "stack", "plus", "plus_circle", "info", "subtitles", "eye", "x", "sort", "dots_vertical", "share", "check_circle", "trash", "download", "refresh", "keyboard", "lightning",
                                     "check_mark", "cat_sports", "cat_news", "cat_kids", "cat_music", "cat_uhd", "play", "pause", "volume", "mute", "pip", "fullscreen", "broadcast", "windows"};
        int i = 0;
        for (const char *kind : kinds) {
            p.drawPixmap(4 + (i % 12) * 30, 4 + (i / 12) * 30, icons::navIcon(QString::fromLatin1(kind), theme::TEXT_HI, 22).pixmap(QSize(22, 22)));
            ++i;
        }
    }
    glyphs.save(QDir(g_dir).filePath(QStringLiteral("glyphs.png")));

    QImage window = canvas(4 * 20, 3 * 20);
    {
        QPainter p(&window);
        const char *const kinds[] = {"min", "max", "restore", "close"};
        int i = 0;
        for (const char *kind : kinds) {
            p.drawPixmap(4 + i * 20, 4, icons::winIcon(QString::fromLatin1(kind), theme::TEXT_HI, 12).pixmap(QSize(12, 12)));
            p.drawPixmap(4 + i * 20, 24, icons::winIcon(QString::fromLatin1(kind), theme::TEXT_HI, 12).pixmap(QSize(12, 12), QIcon::Disabled));
            ++i;
        }
        p.drawPixmap(4, 44, icons::categoryIcon(theme::TEXT_DIM, 16).pixmap(QSize(16, 16)));
        p.drawPixmap(24, 44, icons::channelIcon(theme::TEXT_DIM, 16).pixmap(QSize(16, 16)));
        p.drawPixmap(44, 44, icons::favoriteIcon(std::nullopt, 16).pixmap(QSize(16, 16)));
    }
    window.save(QDir(g_dir).filePath(QStringLiteral("window_glyphs.png")));
}

}  // namespace

namespace {

// The real window in the 51 states of tests/reference/app_shots, step by step, on the stand-in's shots data set, which is what the
// Python app's photograph bench handed its window, with the clock stopped at the same moment. Each state is the window's whole backing store. Hidden: clipped to one
// pixel under every other window.
int shotsApp(const QString &base, const QString &version)
{
    constexpr qint64 frozen = 1800000000;
    appclock::freezeForTests(static_cast<double>(frozen));
    theme::LiveDot::freezeForTests(true);
    config::Config cfg = config::loadConfig();
    cfg.player.mute = true;
    // IPTV_SHOTS_PROFILE names the playlist (one with descenders, say); the reference's is "Bench".
    const QString profile = qEnvironmentVariable("IPTV_SHOTS_PROFILE", QStringLiteral("Bench"));
    config::saveProfiles({config::Profile{profile, base, QStringLiteral("u"), QStringLiteral("p")},
                          config::Profile{QStringLiteral("Other"), QStringLiteral("http://other.test"), QStringLiteral("u"), QStringLiteral("p")}});
    cfg.state.activeProfile = profile;
    cfg.state.lastStreamId = 0;
    const auto saved = [&base](int n) {
        return QJsonObject{{QLatin1String("id"), n + 1},
                           {QLatin1String("name"), QStringLiteral("Channel number %1%2").arg(n + 1).arg(n % 7 == 0 ? QStringLiteral(" 4K") : n % 3 == 0 ? QStringLiteral(" HD") : QString())},
                           {QLatin1String("category"), QStringLiteral("AR | Category number 0")},
                           {QLatin1String("icon"), QStringLiteral("%1/img/%2.png").arg(base).arg(n)},
                           {QLatin1String("epg_id"), QStringLiteral("e%1").arg(n)},
                           {QLatin1String("kind"), QStringLiteral("live")},
                           {QLatin1String("num"), n + 1},
                           {QLatin1String("category_id"), QStringLiteral("0")}};
    };
    QJsonArray recent;
    for (int n = 0; n < 12; ++n) {
        QJsonObject row = saved(n);
        row.insert(QLatin1String("watched_at"), frozen - n * 3600);
        recent.append(row);
    }
    config::saveRecent(profile, recent);
    QJsonArray favorites;
    for (int n = 100; n < 160; ++n)
        favorites.append(saved(n));
    config::saveFavorites(profile, favorites);

    auto client = std::make_shared<xtream::XtreamClient>(base, QStringLiteral("u"), QStringLiteral("p"));
    MainWindow w(&cfg, client);
    w.setAccountInfo(client->authenticate());
    // IPTV_SHOTS_SIZE=WxH photographs a smaller window (a restored one is 1500x800); the reference is 1920x1040.
    QSize size(1920, 1040);
    const QStringList asked = qEnvironmentVariable("IPTV_SHOTS_SIZE").split(QLatin1Char('x'));
    if (asked.size() == 2 && asked[0].toInt() > 0 && asked[1].toInt() > 0)
        size = QSize(asked[0].toInt(), asked[1].toInt());
    w.resize(size);
    w.move(0, 0);
    showHidden(&w);
    const auto spin = [](int ms) {
        QEventLoop loop;
        QTimer::singleShot(ms, &loop, &QEventLoop::quit);
        loop.exec();
    };
    const auto waitFor = [&spin](const std::function<bool()> &condition, int ms) {
        QElapsedTimer clock;
        clock.start();
        while (!condition() && clock.elapsed() < ms)
            spin(20);
    };
    QStringList states;
    const auto shot = [&](const QString &name) {
        spin(120);
        if (auto *store = dynamic_cast<QImage *>(w.backingStore()->paintDevice()))
            store->copy().save(QDir(g_dir).filePath(name + QStringLiteral(".png")));
        states << name;
    };
    const auto notches = [&](QAbstractScrollArea *area, int count, int delta = -120, Qt::KeyboardModifiers modifiers = Qt::NoModifier) {
        for (int i = 0; i < count; ++i) {
            QWidget *vp = area->viewport();
            const QPointF pos(vp->rect().center());
            QWheelEvent event(pos, QPointF(vp->mapToGlobal(pos.toPoint())), QPoint(0, 0), QPoint(0, delta), Qt::NoButton, modifiers, Qt::NoScrollPhase, false);
            QApplication::sendEvent(vp, &event);
            spin(40);
        }
        spin(500);
    };

    // The way the reference pictures got there.
    HomePageProbe home(w.homePage());
    QStackedWidget *stack = home.stack();
    if (!version.isEmpty())
        home.setVersionLabel(version);  // the reference pictures' version: app_shots.py passes it, so the pictures compare
    spin(600);
    w.loadSearchIndex();
    waitFor([&] { return w.hasSearchIndex(); }, 15000);
    w.onHomeNav();
    w.homePage()->goLive();
    spin(150);
    w.openCategory(QStringLiteral("0"));
    waitFor([&] { return w.channelList()->count() == 400; }, 15000);
    w.showHome();
    spin(400);
    waitFor([&] { return home.dashTilesLoaded(); }, 20000);
    spin(600);

    // Home
    QScrollArea *dash = home.dash();
    shot(QStringLiteral("home_top"));
    notches(dash, 6);
    shot(QStringLiteral("home_scrolled"));
    notches(dash, 1, 120);
    shot(QStringLiteral("home_scrolled_back_a_notch"));
    dash->verticalScrollBar()->setValue(0);
    spin(100);

    QScrollArea *rail = home.favRow();
    notches(rail, 5, -120, Qt::ShiftModifier);
    shot(QStringLiteral("rail_wheel"));
    notches(rail, 2, 120, Qt::ShiftModifier);
    shot(QStringLiteral("rail_wheel_back"));
    auto *paddles = rail->findChild<RowPaddles *>(QString(), Qt::FindDirectChildrenOnly);
    paddles->setHoverForTests(true);  // the window is clipped: the real mouse never enters it
    shot(QStringLiteral("rail_paddles"));
    paddles->page(1);
    spin(500);
    shot(QStringLiteral("rail_paged"));
    paddles->page(-1);
    spin(500);
    paddles->setHoverForTests(false);
    rail->horizontalScrollBar()->setValue(rail->horizontalScrollBar()->maximum());
    spin(100);
    shot(QStringLiteral("rail_end"));
    rail->horizontalScrollBar()->setValue(0);
    spin(100);
    home.recentRow()->horizontalScrollBar()->setValue(300);
    spin(100);
    notches(dash, 6);
    shot(QStringLiteral("rail_moved_then_page_scrolled"));
    home.recentRow()->horizontalScrollBar()->setValue(0);
    dash->verticalScrollBar()->setValue(0);
    spin(100);


    // Navigation and the page fade
    for (const char *name : {"favorites", "settings", "home"}) {
        home.clickNav(name);
        spin(700);
        shot(QStringLiteral("nav_") + QString::fromLatin1(name));
    }
    waitFor([&] { return home.favTilesLoaded(); }, 20000);
    home.clickNav("favorites");
    if (motion::holdCrossfadeForTests(stack)) {
        for (int i = 0; i < 3; ++i) {  // the first frames of the fade, for code that prepares it there
            motion::holdCrossfadeForTests(stack);
            QApplication::processEvents();
        }
        spin(300);  // the sidebar's pill lands
        for (double level : {0.75, 0.5, 0.25}) {
            motion::setCrossfadeLevelForTests(stack, level);
            shot(QStringLiteral("fade_home_to_favorites_%1").arg(static_cast<int>(std::lrint(level * 100))));
        }
        motion::finishCrossfade(stack);
        spin(100);
    }

    // Favorites
    QScrollArea *scroll = home.favScroll();
    shot(QStringLiteral("favorites_top"));
    notches(scroll, 8);
    shot(QStringLiteral("favorites_scrolled"));
    scroll->verticalScrollBar()->setValue(0);
    spin(100);

    // Search
    w.homePage()->openSearch();
    spin(500);
    shot(QStringLiteral("search_empty"));
    home.setSearchFilter(QStringLiteral("channel"));
    home.searchInput()->setText(QStringLiteral("channel"));
    home.runSearch();
    spin(800);
    scroll = home.resultsScroll();
    shot(QStringLiteral("search_results"));
    notches(scroll, 8);
    shot(QStringLiteral("search_scrolled"));
    home.searchInput()->clear();
    home.setSearchFilter(QStringLiteral("all"));
    spin(200);

    // Settings
    home.clickNav("settings");
    spin(600);
    shot(QStringLiteral("settings"));
    scroll = static_cast<QScrollArea *>(stack->widget(4));
    if (scroll->verticalScrollBar()->maximum() > 0) {
        notches(scroll, 3);
        shot(QStringLiteral("settings_scrolled"));
        scroll->verticalScrollBar()->setValue(0);
    }

    // The Guide
    w.homePage()->openGuide();
    waitFor([&] { return home.guideReady(); }, 15000);
    spin(1200);
    shot(QStringLiteral("guide_top"));
    scroll = home.guideScroll();
    notches(scroll, 8);
    spin(800);
    shot(QStringLiteral("guide_scrolled"));
    notches(scroll, 3, 120);
    spin(800);
    shot(QStringLiteral("guide_scrolled_back"));
    home.guideHover(home.guideVisibleRow(3));
    spin(100);
    shot(QStringLiteral("guide_row_hovered"));
    home.guideHover(-1);
    spin(100);
    home.guideTick();
    spin(100);
    shot(QStringLiteral("guide_after_a_tick"));
    scroll->verticalScrollBar()->setValue(0);
    spin(100);

    // Live TV
    w.homePage()->goLive();
    spin(400);
    w.showCategories();
    spin(300);
    w.categoryGrid()->freezeMarqueeForTests();
    w.categoryGrid()->list()->viewport()->update();
    shot(QStringLiteral("live_categories"));
    w.openCategory(QStringLiteral("0"));
    spin(600);
    shot(QStringLiteral("live_channels"));
    notches(w.channelList(), 4);
    shot(QStringLiteral("live_channels_scrolled"));
    w.channelList()->verticalScrollBar()->setValue(0);
    w.previewWatchingForTests(1);
    spin(1500);
    shot(QStringLiteral("live_watching"));
    for (const char *state : {"loading", "error", "nomatch", "empty", "banner", "notice"}) {
        w.previewPageStateForTests(QString::fromLatin1(state));
        spin(300);
        shot(QStringLiteral("state_page_%1").arg(QString::fromLatin1(state)));
    }
    w.previewPageStateForTests(QString());
    for (const char *state : {"idle", "opening", "reconnecting", "failed"}) {
        w.previewVideoStateForTests(QString::fromLatin1(state));
        spin(300);
        shot(QStringLiteral("state_video_%1").arg(QString::fromLatin1(state)));
    }
    w.previewVideoStateForTests(QString());
    w.previewFullscreenForTests(1);
    spin(800);
    shot(QStringLiteral("live_fullscreen"));
    w.previewPipForTests(QSize(480, 270));
    spin(800);
    shot(QStringLiteral("pip"));
    w.previewPipForTests(QSize(160, 90));
    spin(800);
    shot(QStringLiteral("pip_min"));
    fprintf(stdout, "{\"states\": %d}\n", static_cast<int>(states.size()));
    fflush(stdout);
    w.controller()->stop();
    w.videoWidget()->shutdown();
    return 0;
}

}  // namespace

int benchShots(int argc, char **argv)
{
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    if (argc != 3 && argc != 5 && argc != 7) {
        fputs("usage: iptv_bench shots DIR [--app BASE [--version V]]\n", stderr);
        return 64;
    }
    g_dir = QString::fromLocal8Bit(argv[2]);
    QDir().mkpath(g_dir);
    QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);
    QApplication app(argc, argv);
    theme::LiveDot::freezeForTests(true);
    if (argc == 5 || argc == 7) {
        config::Config cfg = config::loadConfig();
        theme::setAccent(cfg.ui.accent);
        theme::applyTheme(&app);
        QString error;
        if (!loadMpvApi(qEnvironmentVariable("IPTV_LIBMPV", QCoreApplication::applicationDirPath() + QStringLiteral("/../deps/libmpv/libmpv-2.dll")), &error))
            return 2;
        const int code = shotsApp(QString::fromLocal8Bit(argv[4]), argc == 7 ? QString::fromLocal8Bit(argv[6]) : QString());
        fflush(nullptr);
        TerminateProcess(GetCurrentProcess(), static_cast<UINT>(code));
        return code;
    }
    theme::setAccent(QStringLiteral("violet"));
    theme::applyTheme(&app);
    sceneTitlebar();
    sceneEmptyStates();
    sceneMenuHeader();
    sceneDialogs();
    sceneLogin();
    sceneUpdate();
    sceneSplash();
    sceneRail();
    sceneCardShadow();
    sceneArt();
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), 0);
    return 0;
}
