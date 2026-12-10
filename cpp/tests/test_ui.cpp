// The UI tables against tests/fixtures, recorded from the Python app (git tag python-final) and kept by hand since.

#include "startup.h"
#include "tests.h"
#include "ui/dialogs.h"
#include "ui/icons.h"
#include "ui/live_browser.h"
#include "ui/login.h"
#include "ui/menus.h"
#include "ui/poster_art.h"
#include "ui/pyrandom.h"
#include "ui/svg_icons.h"
#include "ui/textfmt.h"
#include "ui/theme.h"
#include "ui/titlebar.h"
#include "ui/widgets.h"
#include "xtream/client.h"

#include <QApplication>
#include <QCryptographicHash>
#include <QDir>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QMenu>
#include <QPointer>
#include <QPushButton>
#include <QSet>
#include <QSignalSpy>
#include <QTest>
#include <QWheelEvent>
#include <QWidgetAction>

namespace {

QJsonObject fixture(const char *name)
{
    QFile f(QStringLiteral(IPTV_TEST_FIXTURES "/") + QLatin1String(name));
    if (!f.open(QIODevice::ReadOnly))
        return {};
    return QJsonDocument::fromJson(f.readAll()).object();
}

QByteArray sha256(const QString &text)
{
    return QCryptographicHash::hash(text.toUtf8(), QCryptographicHash::Sha256).toHex();
}

// The temp folder differs per machine and per run, so both sides hash the stylesheet with it masked.
QString masked(QString qss)
{
    qss.replace(QDir::tempPath() + QStringLiteral("/IPTVPlayer-ui"), QStringLiteral("TEMP/IPTVPlayer-ui"));
    return qss;
}

}  // namespace

class TestUi : public QObject {
    Q_OBJECT
private slots:
    // Only the app's main() allows a real provider. A test or bench binary never does, so it keeps refusing every host but the stand-in's,
    // in the profile dialog and at startup alike.
    void testBinariesRefuseRealHosts()
    {
        QVERIFY(!startup::realProvidersAllowed());
        QVERIFY(startup::refusedHost(QStringLiteral("http://192.0.2.1:8080")).has_value());
        QVERIFY(startup::refusedHost(QStringLiteral("panel.example.com:8080")).has_value());
        QVERIFY(!startup::refusedHost(QStringLiteral("http://127.0.0.1:8080")).has_value());
        QVERIFY(!startup::refusedHost(QStringLiteral("localhost:8080")).has_value());
    }

    // A drag along the volume pill passes through every level, from 0 at its left end (under the speaker) to 100 at its right end, never
    // skipping one; a tap on the speaker mutes, a drag from there picks levels; a wheel notch nudges by 5, and a touchpad's small deltas
    // add up to the same.
    void theVolumePillPicksEveryLevel()
    {
        VolumePill pill;
        QSignalSpy picked(&pill, &VolumePill::volumePicked);
        QSignalSpy nudged(&pill, &VolumePill::volumeNudged);
        QSignalSpy muted(&pill, &VolumePill::muteClicked);
        const int y = pill.height() / 2;
        const auto mouse = [&pill, y](QEvent::Type type, int x) {
            QMouseEvent event(type, QPointF(x, y), pill.mapToGlobal(QPointF(x, y)), type == QEvent::MouseMove ? Qt::NoButton : Qt::LeftButton,
                              type == QEvent::MouseButtonRelease ? Qt::NoButton : Qt::LeftButton, Qt::NoModifier);
            QApplication::sendEvent(&pill, &event);
        };
        mouse(QEvent::MouseButtonPress, pill.width());
        for (int x = pill.width(); x >= 0; --x)
            mouse(QEvent::MouseMove, x);
        for (int x = 0; x <= pill.width(); ++x)
            mouse(QEvent::MouseMove, x);
        mouse(QEvent::MouseButtonRelease, pill.width());
        QList<int> levels;
        for (const QList<QVariant> &args : std::as_const(picked))
            levels.append(args.at(0).toInt());
        QCOMPARE(levels.first(), 100);
        int previous = levels.first();
        QSet<int> seen;
        for (const int level : std::as_const(levels)) {
            QVERIFY2(qAbs(level - previous) <= 1, qPrintable(QStringLiteral("jumped from %1 to %2").arg(previous).arg(level)));
            previous = level;
            seen.insert(level);
        }
        for (int level = 0; level <= 100; ++level)
            QVERIFY2(seen.contains(level), qPrintable(QStringLiteral("never picked %1").arg(level)));
        QCOMPARE(muted.size(), 0);

        // The fill ends under the cursor, over the speaker too: wherever a drag is, the level it picks fills to, within a pixel.
        picked.clear();
        mouse(QEvent::MouseButtonPress, pill.width());
        for (int x = pill.width(); x >= 0; --x) {
            mouse(QEvent::MouseMove, x);
            const double edge = pill.fillEdge(picked.last().at(0).toInt());
            QVERIFY2(qAbs(edge - x) <= 1.0, qPrintable(QStringLiteral("cursor at %1, fill ends at %2").arg(x).arg(edge)));
        }
        mouse(QEvent::MouseButtonRelease, 0);
        QCOMPARE(picked.last().at(0).toInt(), 0);
        QCOMPARE(pill.fillEdge(0), 0.0);
        QCOMPARE(pill.fillEdge(100), static_cast<double>(pill.width()));

        // A tap on the speaker mutes and picks nothing; a drag that starts there picks levels, down to 0 at the left end.
        picked.clear();
        mouse(QEvent::MouseButtonPress, 20);
        mouse(QEvent::MouseButtonRelease, 20);
        QCOMPARE(muted.size(), 1);
        QCOMPARE(picked.size(), 0);
        mouse(QEvent::MouseButtonPress, 30);
        for (int x = 30; x >= 0; --x)
            mouse(QEvent::MouseMove, x);
        mouse(QEvent::MouseButtonRelease, 0);
        QCOMPARE(muted.size(), 1);
        QVERIFY(!picked.isEmpty());
        QCOMPARE(picked.last().at(0).toInt(), 0);

        const auto wheel = [&pill, y](int delta) {
            QWheelEvent event(QPointF(80, y), pill.mapToGlobal(QPointF(80, y)), QPoint(), QPoint(0, delta), Qt::NoButton, Qt::NoModifier,
                              Qt::NoScrollPhase, false);
            QApplication::sendEvent(&pill, &event);
        };
        wheel(120);
        QCOMPARE(nudged.size(), 1);
        QCOMPARE(nudged.takeFirst().at(0).toInt(), 5);
        for (int i = 0; i < 4; ++i)
            wheel(-30);
        int total = 0;
        for (const QList<QVariant> &args : std::as_const(nudged))
            total += args.at(0).toInt();
        QCOMPARE(total, -5);
    }

    void stylesheetsMatchPython()
    {
        const QJsonObject data = fixture("theme.json");
        QVERIFY(!data.isEmpty());
        const QJsonObject accents = data.value(QLatin1String("accents")).toObject();
        QCOMPARE(accents.size(), theme::accentPresets().size());
        for (auto it = accents.begin(); it != accents.end(); ++it) {
            QCOMPARE(theme::setAccent(it.key()), it.key());
            const QJsonObject row = it.value().toObject();
            QCOMPARE(sha256(masked(theme::STYLESHEET)), row.value(QLatin1String("stylesheet")).toString().toLatin1());
            QCOMPARE(sha256(masked(theme::OSD_STYLE)), row.value(QLatin1String("osd")).toString().toLatin1());
            QCOMPARE(theme::ACCENT_FILL, row.value(QLatin1String("ACCENT_FILL")).toString());
            QCOMPARE(theme::GRAD_HERO, row.value(QLatin1String("GRAD_HERO")).toString());
        }
        QCOMPARE(theme::setAccent(QStringLiteral("no such accent")), QStringLiteral("violet"));
    }

    void colourHelpersMatchPython()
    {
        QCOMPARE(theme::qcolor(QStringLiteral("rgba(1,2,3,4)")), QColor(1, 2, 3, 4));
        QCOMPARE(theme::qcolor(QStringLiteral("#7C6CFF")), QColor(0x7C, 0x6C, 0xFF));
        QCOMPARE(theme::rgba(QStringLiteral("#7C6CFF"), 36), QStringLiteral("rgba(124,108,255,36)"));
        const QJsonObject data = fixture("theme.json");
        QCOMPARE(theme::mix(QStringLiteral("#7C6CFF"), QStringLiteral("#13142A"), 0.085), data.value(QLatin1String("mix_sample")).toString());
    }

    void randomMatchesPython()
    {
        const QJsonObject data = fixture("theme.json");
        const QJsonArray rows = data.value(QLatin1String("random")).toArray();
        QVERIFY(rows.size() >= 4);
        for (const QJsonValue &value : rows) {
            const QJsonObject row = value.toObject();
            PyRandom rnd(static_cast<uint32_t>(row.value(QLatin1String("seed")).toDouble()));
            const QJsonArray expected = row.value(QLatin1String("values")).toArray();
            for (const QJsonValue &v : expected)
                QCOMPARE(rnd.random(), v.toDouble());
        }
    }

    void motifsAndKindsMatchPython()
    {
        const QJsonObject data = fixture("theme.json");
        const QJsonObject motifs = data.value(QLatin1String("motifs")).toObject();
        QVERIFY(motifs.size() >= 10);
        for (auto it = motifs.begin(); it != motifs.end(); ++it)
            QCOMPARE(poster_art::motifIndex(it.key()), it.value().toInt());
        const QJsonObject kinds = data.value(QLatin1String("category_kinds")).toObject();
        QVERIFY(kinds.size() >= 10);
        for (auto it = kinds.begin(); it != kinds.end(); ++it)
            QCOMPARE(icons::categoryKind(it.key()), it.value().toString());
    }

    void casefoldMatchesPython()
    {
        const QJsonObject folds = fixture("theme.json").value(QLatin1String("casefold")).toObject();
        QVERIFY(folds.size() >= 40);
        for (auto it = folds.begin(); it != folds.end(); ++it)
            QCOMPARE(textfmt::casefold(it.key()), it.value().toString());
    }

    void hostsMatchPython()
    {
        QFile f(QStringLiteral(IPTV_TEST_FIXTURES "/hosts.json"));
        QVERIFY(f.open(QIODevice::ReadOnly));
        const QJsonArray rows = QJsonDocument::fromJson(f.readAll()).array();
        QVERIFY(rows.size() >= 40);
        for (const QJsonValue &value : rows) {
            const QJsonObject row = value.toObject();
            const QString host = row[QLatin1String("host")].toString();
            QCOMPARE(xtream::XtreamClient::normalizeHost(host), row[QLatin1String("normalized")].toString());
            const std::optional<QString> problem = xtream::XtreamClient::hostProblem(host);
            QVERIFY2((problem ? QJsonValue(*problem) : QJsonValue()) == row[QLatin1String("problem")], qPrintable(host + QStringLiteral(" -> ") + problem.value_or(QStringLiteral("no problem"))));
            QCOMPARE(xtream::XtreamClient(host, QStringLiteral("u"), QStringLiteral("p")).displayHost(), row[QLatin1String("display")].toString());
        }
    }

    void everyPaintedKindIsInTheSvgSet()
    {
        // Why icons.cpp has no hand-painted fallback glyphs: nothing ever reached them.
        for (const char *kind : {"home", "live", "movie", "series", "star", "search", "settings", "guide", "clock", "tag", "globe", "user", "lock", "menu", "chevron", "chevron_left",
                                 "funnel", "caret", "shield", "stack", "plus", "plus_circle", "info", "subtitles", "eye", "x", "sort", "dots_vertical", "film_strip", "share", "check_circle",
                                 "trash", "download", "refresh", "keyboard", "lightning", "play", "pause", "volume", "mute", "pip", "fullscreen", "skip_back", "skip_forward", "broadcast"})
            QVERIFY2(svg_icons::has(QString::fromLatin1(kind)), kind);
    }

    void dialogAnswers()
    {
        {
            dialogs::CardDialog d(nullptr, QStringLiteral("Title"));
            QPushButton *go = d.addButton(QStringLiteral("Go"), QStringLiteral("go"), QStringLiteral("primary"), true);
            d.addButton(QStringLiteral("Cancel"), QStringLiteral("cancel"));
            d.show();
            QVERIFY(go->isDefault());
            go->click();
            QCOMPARE(d.result(), int(QDialog::Accepted));
            QCOMPARE(d.resultKey(), QStringLiteral("go"));
            QVERIFY(!d.isVisible());
        }
        {
            dialogs::CardDialog d(nullptr, QStringLiteral("Title"));
            QPushButton *cancel = d.addButton(QStringLiteral("Cancel"), QStringLiteral("cancel"));
            d.show();
            cancel->click();
            QCOMPARE(d.result(), int(QDialog::Rejected));
            QCOMPARE(d.resultKey(), QStringLiteral("cancel"));
        }
        {
            dialogs::CardDialog d(nullptr, QStringLiteral("Title"));
            d.addButton(QStringLiteral("OK"), QStringLiteral("ok"), QStringLiteral("primary"), true);
            d.show();
            d.findChild<QPushButton *>(QStringLiteral("DialogClose"))->click();
            QCOMPARE(d.result(), int(QDialog::Rejected));
            QVERIFY(!d.resultKey());
        }
        {
            dialogs::CardDialog d(nullptr, QStringLiteral("Title"));
            d.addButton(QStringLiteral("OK"), QStringLiteral("ok"), QStringLiteral("primary"), true);
            d.show();
            QTest::keyClick(&d, Qt::Key_Escape);
            QCOMPARE(d.result(), int(QDialog::Rejected));
            QVERIFY(!d.resultKey());
        }
        {
            // Button roles reach the stylesheet through object names.
            dialogs::CardDialog d(nullptr, QStringLiteral("Title"));
            QCOMPARE(d.addButton(QStringLiteral("A"), QStringLiteral("a"), QStringLiteral("primary"))->objectName(), QStringLiteral("HeroResume"));
            QCOMPARE(d.addButton(QStringLiteral("B"), QStringLiteral("b"), QStringLiteral("danger"))->objectName(), QStringLiteral("DangerPill"));
            QCOMPARE(d.addButton(QStringLiteral("C"), QStringLiteral("c"))->objectName(), QStringLiteral("LoginCancelBtn"));
        }
    }

    void accountChip()
    {
        const auto tone = [](const QString &status) {
            dialogs::AccountDialog d(nullptr, QStringLiteral("P"), status, {});
            return d.findChild<QLabel *>(QStringLiteral("StatusChip"))->property("tone").toString();
        };
        QCOMPARE(tone(QStringLiteral("Active")), QStringLiteral("ok"));
        QCOMPARE(tone(QStringLiteral("ACTIVE")), QStringLiteral("ok"));
        QCOMPARE(tone(QStringLiteral("Expired")), QStringLiteral("bad"));
    }

    void splashSkipAndClose()
    {
        auto *splash = new ConnectingSplash(QStringLiteral("My playlist"), QStringLiteral("host:80"));
        QPointer<ConnectingSplash> alive(splash);
        QSignalSpy skips(splash, &ConnectingSplash::skipRequested);
        auto *link = splash->findChild<QPushButton *>(QStringLiteral("SplashSkip"));
        QVERIFY(link);
        splash->showCentered();
        QVERIFY(splash->isVisible());
        QVERIFY(!link->isVisible());

        // Alt+F4 while connecting means "don't wait", not "quit".
        splash->close();
        QVERIFY(splash->isVisible());
        QCOMPARE(skips.count(), 1);

        QTest::keyClick(splash, Qt::Key_Escape);  // no link yet, nothing to skip
        QCOMPARE(skips.count(), 1);

        QTRY_VERIFY_WITH_TIMEOUT(link->isVisible(), 4000);
        QTest::keyClick(splash, Qt::Key_Escape);
        QCOMPARE(skips.count(), 2);
        link->click();
        QCOMPARE(skips.count(), 3);

        splash->setStatus(QStringLiteral("Loading…"), false);
        QVERIFY(!link->isVisible());
        QCOMPARE(splash->findChild<QLabel *>(QStringLiteral("SplashStatus"))->text(), QStringLiteral("Loading…"));

        // Long names stay inside the card, cut in the middle.
        splash->setTarget(QString(300, QLatin1Char('x')), {});
        const QLabel *title = splash->findChild<QLabel *>(QStringLiteral("SplashTitle"));
        QVERIFY(title->text().contains(QChar(0x2026)));
        QVERIFY(!splash->findChild<QLabel *>(QStringLiteral("SplashHost"))->isVisibleTo(splash));

        splash->dismiss();
        QVERIFY(!splash->isVisible());
        QCOMPARE(skips.count(), 3);
        QTRY_VERIFY(alive.isNull());
    }

    void titleBarSignals()
    {
        TitleBar bar;
        bar.resize(900, 40);
        bar.show();
        QSignalSpy minimize(&bar, &TitleBar::minimizeClicked);
        QSignalSpy maximize(&bar, &TitleBar::maximizeClicked);
        QSignalSpy close(&bar, &TitleBar::closeClicked);
        QSignalSpy drag(&bar, &TitleBar::dragRequested);
        QSignalSpy twice(&bar, &TitleBar::doubleClicked);
        bar.findChild<QPushButton *>(QStringLiteral("WinMin"))->click();
        bar.findChild<QPushButton *>(QStringLiteral("WinMax"))->click();
        bar.findChild<QPushButton *>(QStringLiteral("WinClose"))->click();
        QCOMPARE(minimize.count(), 1);
        QCOMPARE(maximize.count(), 1);
        QCOMPARE(close.count(), 1);
        // A press alone isn't a drag: the drag waits for the pointer to move, so a double-click isn't swallowed by the OS move loop.
        QTest::mousePress(&bar, Qt::LeftButton, Qt::NoModifier, QPoint(300, 10));
        QCOMPARE(drag.count(), 0);
        QTest::mouseMove(&bar, QPoint(301, 10));
        QCOMPARE(drag.count(), 0);
        QTest::mouseMove(&bar, QPoint(300 + QApplication::startDragDistance(), 10));
        QCOMPARE(drag.count(), 1);
        QTest::mouseMove(&bar, QPoint(340, 12));
        QCOMPARE(drag.count(), 1);  // once per press
        QTest::mouseRelease(&bar, Qt::LeftButton, Qt::NoModifier, QPoint(340, 12));
        QTest::mouseMove(&bar, QPoint(380, 12));
        QCOMPARE(drag.count(), 1);  // no button held
        QTest::mousePress(&bar, Qt::RightButton, Qt::NoModifier, QPoint(300, 10));
        QTest::mouseMove(&bar, QPoint(360, 10));
        QTest::mouseRelease(&bar, Qt::RightButton, Qt::NoModifier, QPoint(360, 10));
        QCOMPARE(drag.count(), 1);
        QTest::mouseClick(&bar, Qt::LeftButton, Qt::NoModifier, QPoint(300, 10));
        QTest::mouseDClick(&bar, Qt::LeftButton, Qt::NoModifier, QPoint(300, 10));
        QCOMPARE(twice.count(), 1);
        QCOMPARE(drag.count(), 1);

        auto *max = bar.findChild<QPushButton *>(QStringLiteral("WinMax"));
        bar.setMaximized(true);
        QCOMPARE(max->toolTip(), QStringLiteral("Restore"));
        bar.setMaximized(false);
        QCOMPARE(max->toolTip(), QStringLiteral("Maximize"));

        // The playlist's name sits beside the app's, with no separator: the design's "IPTV Player  Living room".
        const QLabel *profile = bar.findChild<QLabel *>(QStringLiteral("TitleProfile"));
        QVERIFY(profile);
        bar.setProfile(QStringLiteral("My playlist"));
        QCOMPARE(profile->text(), QStringLiteral("My playlist"));
        bar.setProfile({});
        QVERIFY(profile->text().isEmpty());
    }

    void menuHeader()
    {
        QMenu menu;
        const auto [action, header] = addHeader(&menu, QStringLiteral("Title"), QStringLiteral("sub"), QStringLiteral("123"));
        QVERIFY(action && header);
        QCOMPARE(menu.actions().size(), 2);  // the header and its separator
        QVERIFY(menu.actions().at(1)->isSeparator());
        QVERIFY(!action->isEnabled() || action->defaultWidget() == header);
    }

    void emptyStateAction()
    {
        EmptyState state(QStringLiteral("search"), QStringLiteral("Title"), QStringLiteral("Hint"), QStringLiteral("Do it"));
        QSignalSpy clicked(&state, &EmptyState::actionClicked);
        const QList<QPushButton *> buttons = state.findChildren<QPushButton *>();
        QCOMPARE(buttons.size(), 1);
        buttons.first()->click();
        QCOMPARE(clicked.count(), 1);
    }

    void keyboardFocusRing()
    {
        // The ring shows for keyboard focus only: startup focus and click focus stay ring-less.
        theme::applyTheme(qApp);
        QWidget host;
        auto *a = new QPushButton(QStringLiteral("A"), &host);
        auto *b = new QPushButton(QStringLiteral("B"), &host);
        host.show();
        QVERIFY(QTest::qWaitForWindowExposed(&host));
        host.activateWindow();
        QTest::mouseClick(a, Qt::LeftButton);
        a->setFocus(Qt::MouseFocusReason);
        QVERIFY(!a->property("focusVisible").toBool());
        QTest::keyClick(a, Qt::Key_Tab);
        QTRY_VERIFY(b->hasFocus());
        QVERIFY(b->property("focusVisible").toBool());
        QTest::mouseClick(b, Qt::LeftButton);
        a->setFocus(Qt::MouseFocusReason);
        QVERIFY(!a->property("focusVisible").toBool());
    }

    void logoHelpers()
    {
        QImage dark(32, 32, QImage::Format_ARGB32);
        dark.fill(QColor(10, 10, 10));
        QVERIFY(icons::logoPlateNeeded(icons::imageTone(dark).second));
        QImage clear(32, 32, QImage::Format_ARGB32);
        clear.fill(Qt::transparent);
        QCOMPARE(icons::imageTone(clear).second, 0.5);
        QImage red(32, 32, QImage::Format_ARGB32);
        red.fill(QColor(200, 30, 30));
        QCOMPARE(icons::imageTone(red).first, QColor(200, 30, 30));
        QVERIFY(!icons::logoPlateNeeded(0.3));
    }
};

static RegisterTest<TestUi> registerUi;

#include "test_ui.moc"
