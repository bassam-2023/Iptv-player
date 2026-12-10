// The Home page's logic, as the Python app's home page had it: search ranking, caps and filters, the keyboard cursor, the
// Settings pills, the account card, the hero's lines and the Favorites grid. The pictures are app_shots.py's.

#include "tests.h"

#include "appclock.h"
#include "expiry.h"
#include "ui/epg_guide.h"
#include "ui/home_page.h"

#include <QAbstractButton>
#include <QApplication>
#include <QDateTime>
#include <QJsonValue>
#include <QTimeZone>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QScrollArea>
#include <QSignalSpy>
#include <QTest>

namespace {

Stream stream(qint64 id, const QString &name)
{
    Stream s;
    s.id = id;
    s.name = name;
    s.category = QStringLiteral("Sports");
    s.categoryId = QStringLiteral("7");
    return s;
}

QStringList texts(QWidget *root, const char *objectName)
{
    // A label's text, or what a painted title (home::FitTitle) announces as its accessible name.
    QStringList out;
    const QList<QWidget *> widgets = root->findChildren<QWidget *>(QString::fromLatin1(objectName));
    for (const QWidget *w : widgets) {
        if (const auto *label = qobject_cast<const QLabel *>(w))
            out << label->text();
        else if (!w->accessibleName().isEmpty())
            out << w->accessibleName();
    }
    return out;
}

QString text(QWidget *root, const char *objectName)
{
    const QStringList all = texts(root, objectName);
    return all.isEmpty() ? QString() : all.first();
}

void press(QWidget *target, int key)
{
    QKeyEvent event(QEvent::KeyPress, key, Qt::NoModifier);
    QApplication::sendEvent(target, &event);
}

}  // namespace

class HomePageTest : public QObject {
    Q_OBJECT

private slots:
    void searchRanksNamesStartingWithTheQueryFirst()
    {
        HomePage home(QStringLiteral("3.0.0"));
        home.setSearchIndex({stream(1, QStringLiteral("Beta Sports")), stream(2, QStringLiteral("Sports One")), stream(3, QStringLiteral("News")),
                             stream(4, QStringLiteral("Sports Two"))});
        home.searchInput()->setText(QStringLiteral("sports"));
        QTRY_COMPARE(text(&home, "SearchCount"), QStringLiteral("3 results"));
        QCOMPARE(texts(&home, "SearchRowName"), (QStringList{QStringLiteral("Sports One"), QStringLiteral("Sports Two"), QStringLiteral("Beta Sports")}));
        QCOMPARE(text(&home, "SearchGroup"), QStringLiteral("Channels · 3 of 3"));
        // Every term must match, in any order.
        home.searchInput()->setText(QStringLiteral("two sports"));
        QTRY_COMPARE(text(&home, "SearchCount"), QStringLiteral("1 result"));
        QCOMPARE(texts(&home, "SearchRowName"), QStringList{QStringLiteral("Sports Two")});
        // A channel listed twice is one result.
        home.setSearchIndex({stream(5, QStringLiteral("Echo")), stream(5, QStringLiteral("Echo"))});
        home.searchInput()->setText(QStringLiteral("echo"));
        QTRY_COMPARE(text(&home, "SearchCount"), QStringLiteral("1 result"));
    }

    void theAllViewCapsEachGroupAndAFilterShowsMore()
    {
        HomePage home(QStringLiteral("3.0.0"));
        QList<Stream> many;
        for (int i = 0; i < 1200; ++i)
            many << stream(i + 1, QStringLiteral("Channel %1").arg(i + 1));
        home.setSearchIndex(many);
        home.setSearchCategories({Category{QStringLiteral("1"), QStringLiteral("Channel Packs")}});
        home.searchInput()->setText(QStringLiteral("channel"));
        QTRY_COMPARE(text(&home, "SearchCount"), QStringLiteral("1,201 results"));
        QCOMPARE(texts(&home, "SearchGroup"), (QStringList{QStringLiteral("Channels · 12 of 1,200"), QStringLiteral("Categories · 1 of 1")}));
        QCOMPARE(texts(&home, "SearchRowName").size(), 13);
        QWidget *searchPage = home.page(3);
        // Only the capped group has a "Show all" key.
        const QList<QAbstractButton *> links = searchPage->findChildren<QAbstractButton *>(QStringLiteral("SearchShowAll"));
        QCOMPARE(links.size(), 1);
        QCOMPARE(links.first()->text(), QStringLiteral("Show all"));

        // Show all: the channels filter, 150 rows and a note.
        QTest::mouseClick(links.first(), Qt::LeftButton);
        QCOMPARE(texts(&home, "SearchRowName").size(), 150);
        QCOMPARE(text(&home, "SearchMore"), QStringLiteral("Showing the first 150 of 1,200 — keep typing to narrow it down"));
        QCOMPARE(text(&home, "SearchCount"), QStringLiteral("1,200 results"));
    }

    void aChannelsCategoryIsNamedEvenWhenTheIndexLandedFirst()
    {
        // The all-channels index can arrive before the category names; the client then keeps the raw id. Search never shows it: "Live"
        // until the names land, then the name.
        HomePage home(QStringLiteral("3.0.0"));
        Stream early = stream(1, QStringLiteral("Sports One"));
        early.category = early.categoryId;
        home.setSearchIndex({early});
        home.searchInput()->setText(QStringLiteral("sports"));
        QTRY_COMPARE(texts(&home, "SearchRowName"), QStringList{QStringLiteral("Sports One")});
        QCOMPARE(texts(&home, "SearchRowMeta"), QStringList{QStringLiteral("Live")});
        home.setSearchCategories({Category{QStringLiteral("7"), QStringLiteral("UK | Arena")}});  // not a match for "sports" itself
        home.refreshSearch();
        QTRY_COMPARE(texts(&home, "SearchRowMeta"), QStringList{QStringLiteral("UK | Arena")});
    }

    void noMatchesShowsTheEmptyStateWithTheQuery()
    {
        HomePage home(QStringLiteral("3.0.0"));
        home.setSearchIndex({stream(1, QStringLiteral("News"))});
        home.searchInput()->setText(QStringLiteral("  zebra "));
        QTRY_VERIFY(texts(&home, "EmptyTitle").contains(QStringLiteral("No matches for “zebra”")));
        QCOMPARE(text(&home, "SearchCount"), QString());
        home.searchInput()->clear();  // clearing is instant
        QCOMPARE(texts(&home, "SearchRowName"), QStringList());
    }

    void theKeyboardCursorMovesAndEnterOpens()
    {
        HomePage home(QStringLiteral("3.0.0"));
        home.setSearchIndex({stream(1, QStringLiteral("Sports One")), stream(2, QStringLiteral("Sports Two")), stream(3, QStringLiteral("Sports Three"))});
        QSignalSpy chosen(&home, &HomePage::channelChosen);
        home.searchInput()->setText(QStringLiteral("sports"));
        QTRY_COMPARE(texts(&home, "SearchRowName").size(), 3);
        const auto selected = [&home] {
            QStringList out;
            const QList<QFrame *> rows = home.findChildren<QFrame *>(QStringLiteral("SearchRow"));
            for (const QFrame *row : rows)
                if (row->property("selected").toBool())
                    out << row->findChild<QLabel *>(QStringLiteral("SearchRowName"))->text();
            return out;
        };
        QCOMPARE(selected(), QStringList{QStringLiteral("Sports One")});
        press(home.searchInput(), Qt::Key_Down);
        press(home.searchInput(), Qt::Key_Down);
        press(home.searchInput(), Qt::Key_Down);  // stops at the last
        QCOMPARE(selected(), QStringList{QStringLiteral("Sports Three")});
        press(home.searchInput(), Qt::Key_Up);
        QCOMPARE(selected(), QStringList{QStringLiteral("Sports Two")});
        press(home.searchInput(), Qt::Key_Return);
        QCOMPARE(chosen.count(), 1);
        QCOMPARE(chosen.first().first().value<Stream>().id, 2);
        press(home.searchInput(), Qt::Key_Escape);
        QCOMPARE(home.searchInput()->text(), QString());
    }

    void theDecoderPillReadsIdleSoftwareOrGpu()
    {
        HomePage home(QStringLiteral("3.0.0"));
        home.openSettings();
        const auto hint = [&home] {
            for (QLabel *label : home.findChildren<QLabel *>(QStringLiteral("SettingsRowHint")))
                if (label->text().contains(QStringLiteral("decod")) || label->text().contains(QStringLiteral("GPU")) || label->text().contains(QStringLiteral("CPU")))
                    return label->text();
            return QString();
        };
        home.setDecoder(QStringLiteral("—"), false);  // nothing decoded yet: what the window sends at first
        QCOMPARE(text(&home, "DecoderPillText"), QStringLiteral("Idle"));
        QCOMPARE(hint(), QStringLiteral("Shows the active decoder while something plays"));
        home.setDecoder(QStringLiteral("NVDEC (HW)"), true);
        QCOMPARE(text(&home, "DecoderPillText"), QStringLiteral("NVDEC (HW)"));
        QCOMPARE(hint(), QStringLiteral("GPU accelerated"));
        home.setDecoder(QStringLiteral("Software"), false);
        QCOMPARE(hint(), QStringLiteral("Decoding on the CPU — the GPU path isn't available"));
        home.setDecoder(QString(), false);
        QCOMPARE(text(&home, "DecoderPillText"), QStringLiteral("Idle"));
    }

    void theAccountCardNeverShowsAQuestionMark()
    {
        HomePage home(QStringLiteral("3.0.0"));
        home.setAccount(QStringLiteral("Home"), QStringLiteral("Active"), QStringLiteral("17 Mar 2030, 20:46"), QStringLiteral("0"), QStringLiteral("1"));
        QCOMPARE(texts(&home, "AccountMetaValue"), (QStringList{QStringLiteral("17 Mar 2030, 20:46"), QStringLiteral("0 / 1")}));
        QCOMPARE(text(&home, "AccountBadgeText"), QStringLiteral("Active"));
        home.setAccount(QStringLiteral("Home"), QStringLiteral("Expired"), QString(), QStringLiteral("?"), QStringLiteral("2"));
        QCOMPARE(texts(&home, "AccountMetaValue"), QStringList{QStringLiteral("2 max")});
        home.setAccount(QStringLiteral("Home"), QString(), QString(), QString(), QString());
        QCOMPARE(texts(&home, "AccountMetaValue"), QStringList());
    }

    void theAccountCardCountsTheDaysLeft()
    {
        HomePage home(QStringLiteral("3.0.0"));
        const auto tone = [&home] {
            for (const QLabel *label : home.findChildren<QLabel *>(QStringLiteral("AccountMetaValue")))
                if (label->property("tone").isValid())
                    return label->property("tone").toString();
            return QString();
        };
        home.setAccount(QStringLiteral("Home"), QStringLiteral("Active"), QStringLiteral("17 Mar 2030, 20:46"), QStringLiteral("0"), QStringLiteral("1"), 1198);
        QCOMPARE(texts(&home, "AccountMetaLabel"), (QStringList{QStringLiteral("Expires"), QStringLiteral("Days left"), QStringLiteral("Connections")}));
        QCOMPARE(texts(&home, "AccountMetaValue"), (QStringList{QStringLiteral("17 Mar 2030, 20:46"), QStringLiteral("1198"), QStringLiteral("0 / 1")}));
        QCOMPARE(tone(), QString());
        home.setAccount(QStringLiteral("Home"), QStringLiteral("Active"), QStringLiteral("25 Dec 2026, 20:46"), QStringLiteral("0"), QStringLiteral("1"), 21);
        QCOMPARE(texts(&home, "AccountMetaValue").value(1), QStringLiteral("21"));
        QCOMPARE(tone(), QStringLiteral("warn"));
        home.setAccount(QStringLiteral("Home"), QStringLiteral("Active"), QStringLiteral("1 Dec 2026, 20:46"), QStringLiteral("0"), QStringLiteral("1"), -1);
        QCOMPARE(texts(&home, "AccountMetaValue").value(1), QStringLiteral("0"));
        QCOMPARE(tone(), QStringLiteral("bad"));
        // Never ends: no count.
        home.setAccount(QStringLiteral("Home"), QStringLiteral("Active"), QStringLiteral("Never (unlimited)"), QStringLiteral("0"), QStringLiteral("1"));
        QCOMPARE(texts(&home, "AccountMetaLabel"), (QStringList{QStringLiteral("Expires"), QStringLiteral("Connections")}));
    }

    void theDaysLeftAreCalendarDays()
    {
        const QDateTime now(QDate(2026, 12, 5), QTime(22, 0), QTimeZone::UTC);
        const auto at = [](int y, int m, int d, int h, int min) { return QDateTime(QDate(y, m, d), QTime(h, min), QTimeZone::UTC).toSecsSinceEpoch(); };
        QCOMPARE(expiry::daysLeft(at(2026, 12, 26, 2, 0), now), 21);  // 20 days and 4 hours, but the 26th is 21 days away
        QCOMPARE(expiry::daysLeft(at(2026, 12, 6, 0, 30), now), 1);
        QCOMPARE(expiry::daysLeft(at(2026, 12, 5, 23, 0), now), 0);
        QCOMPARE(expiry::daysLeft(at(2026, 12, 5, 22, 0), now), -1);  // the moment itself has passed
        QCOMPARE(expiry::daysLeft(at(2026, 11, 1, 0, 0), now), -1);
        QCOMPARE(expiry::timestamp(QJsonValue(QStringLiteral("1900000000"))), std::optional<qint64>(1900000000));
        QCOMPARE(expiry::timestamp(QJsonValue(1900000000.0)), std::optional<qint64>(1900000000));
        for (const QJsonValue &never : {QJsonValue(), QJsonValue(QJsonValue::Undefined), QJsonValue(QString()), QJsonValue(QStringLiteral("null")),
                                        QJsonValue(QStringLiteral("0")), QJsonValue(0), QJsonValue(QStringLiteral("soon"))})
            QVERIFY(!expiry::timestamp(never));
        // On appclock's now, in local time.
        const qint64 frozen = QDateTime(QDate(2026, 12, 5), QTime(12, 0)).toSecsSinceEpoch();
        appclock::freezeForTests(static_cast<double>(frozen));
        QCOMPARE(expiry::daysLeft(QJsonValue(QString::number(QDateTime(QDate(2027, 1, 5), QTime(12, 0)).toSecsSinceEpoch()))), std::optional<int>(31));
        QVERIFY(!expiry::daysLeft(QJsonValue()));
        appclock::freezeForTests(-1.0);
    }

    void theStartWarnsInTheLastThreeWeeks()
    {
        const QDateTime now(QDate(2026, 12, 5), QTime(22, 0), QTimeZone::UTC);
        const auto at = [](int y, int m, int d) { return QDateTime(QDate(y, m, d), QTime(20, 46), QTimeZone::UTC).toSecsSinceEpoch(); };
        QVERIFY(!expiry::startWarning(QStringLiteral("Home"), at(2026, 12, 27), now));  // 22 days
        const std::optional<expiry::Warning> soon = expiry::startWarning(QStringLiteral("Home %1"), at(2026, 12, 26), now);
        QVERIFY(soon);
        QCOMPARE(soon->title, QStringLiteral("Your subscription ends soon"));
        QCOMPARE(soon->text, QStringLiteral("“Home %1” ends in 21 days, on 26 Dec 2026 at 20:46.\n\nRenew it with your provider to keep watching without a break."));
        QVERIFY(expiry::startWarning(QStringLiteral("Home"), at(2026, 12, 6), now)->text.startsWith(QStringLiteral("“Home” ends tomorrow, 6 Dec 2026 at 20:46.")));
        QVERIFY(expiry::startWarning(QStringLiteral("Home"), QDateTime(QDate(2026, 12, 5), QTime(23, 30), QTimeZone::UTC).toSecsSinceEpoch(), now)
                    ->text.startsWith(QStringLiteral("“Home” ends today at 23:30.")));
        const std::optional<expiry::Warning> ended = expiry::startWarning(QStringLiteral("Home"), at(2026, 12, 1), now);
        QCOMPARE(ended->title, QStringLiteral("Your subscription has ended"));
        QVERIFY(ended->text.startsWith(QStringLiteral("“Home” ended on 1 Dec 2026 at 20:46.")));
    }

    void theHeroShowsTheChannelAndItsProgramme()
    {
        appclock::freezeForTests(1800000000.0);
        HomePage home(QStringLiteral("3.0.0"));
        home.setContinue(QString());
        QCOMPARE(text(&home, "SpotTitle"), QStringLiteral("Nothing playing yet"));
        QCOMPARE(text(&home, "SpotProgram"), QStringLiteral("Pick a channel from Live TV to get started"));
        home.setContinue(QStringLiteral("Sports One HD"), QStringLiteral("Live now"));
        QCOMPARE(text(&home, "SpotTitle"), QStringLiteral("Sports One HD"));
        QCOMPARE(text(&home, "SpotProgram"), QString());  // never a second "Live now" line
        const qint64 now = 1800000000;
        home.setNowNext(QStringLiteral("The Match"), QStringLiteral("Highlights"), 0.4, now - 600, now + 1080);
        QCOMPARE(text(&home, "SpotProgram"), QStringLiteral("The Match"));
        // The design's progress row: start, the bar, end and what's left. "Up next" stays with Live TV's panel.
        const QStringList times{QDateTime::fromSecsSinceEpoch(now - 600).toString(QStringLiteral("HH:mm")),
                                QDateTime::fromSecsSinceEpoch(now + 1080).toString(QStringLiteral("HH:mm"))};
        QCOMPARE(texts(&home, "SpotTime"), times);
        QCOMPARE(text(&home, "SpotLeft"), QStringLiteral("18 min left"));
        const QLabel *sub = home.findChild<QLabel *>(QStringLiteral("SpotSub"));
        QVERIFY(sub && sub->isHidden());
        appclock::freezeForTests(-1.0);
    }

    void theListShelfDropsTheCountAndLongNamesAreElided()
    {
        HomePage home(QStringLiteral("3.0.0"));
        home.setTrending(QStringLiteral("Sports (1,024)"), {stream(1, QStringLiteral("A"))});
        QVERIFY(texts(&home, "SectionTitle").contains(QStringLiteral("From Sports")));
        home.setTrending(QStringLiteral("From abroad"), {stream(1, QStringLiteral("A"))});
        QVERIFY(texts(&home, "SectionTitle").contains(QStringLiteral("From abroad")));
        home.setTrending(QString(), {});
        QVERIFY(texts(&home, "SectionTitle").contains(QStringLiteral("More channels")));
        home.setProfiles({config::Profile{QStringLiteral("A very long playlist name indeed"), QStringLiteral("http://a.test"), {}, {}}},
                         QStringLiteral("A very long playlist name indeed"));
        QCOMPARE(text(&home, "SpotProfileName"), QStringLiteral("A very long playlist …"));
        // The card paints its name, elided to its width, and announces it whole.
        QCOMPARE(text(&home, "AmPlaylistCard"), QStringLiteral("A very long playlist name indeed"));
    }

    void theFavoritesGridFitsAsManyTilesAsTheWidthHolds()
    {
        HomePage home(QStringLiteral("3.0.0"));
        QList<Stream> favorites;
        for (int i = 0; i < 7; ++i)
            favorites << stream(i + 1, QStringLiteral("Fav %1").arg(i + 1));
        home.resize(232 + 40 * 2 + 3 * 248 + 20 + 30, 900);  // sidebar, gutters, three tiles and their gaps, a little spare
        home.openFavorites();
        home.setFavorites(favorites);
        home.show();
        QApplication::processEvents();
        QTest::qWait(50);
        const auto columns = [&home] {
            QSet<int> xs;
            for (QWidget *tile : home.favoritesScroll()->widget()->findChildren<QWidget *>(QStringLiteral("TileCol")))
                xs.insert(tile->x());
            return xs.size();
        };
        QTRY_COMPARE(columns(), 3);
        QCOMPARE(text(home.page(2), "PageSubtitle"), QStringLiteral("7 channels · Enter or click to watch"));
        home.setFavorites({});
        QCOMPARE(text(home.page(2), "PageSubtitle"), QStringLiteral("Channels you star show up here"));
    }

    void theGuideAsksForTheRowsOnScreenOnce()
    {
        HomePage home(QStringLiteral("3.0.0"));
        home.resize(1600, 900);
        QSignalSpy asked(&home, &HomePage::guideEpgRequested);
        home.openGuide();
        home.show();
        QList<Stream> channels;
        for (int i = 0; i < 300; ++i)
            channels << stream(i + 1, QStringLiteral("Ch %1").arg(i + 1));
        home.setGuideChannels(channels);
        QTRY_VERIFY(asked.count() > 3);
        const qsizetype first = asked.count();
        QVERIFY(first < 30);  // the rows on screen, not all 300
        // The rows that answered keep their programmes when the guide reopens; one that never answered is asked again, as in Python.
        for (const QList<QVariant> &call : std::as_const(asked))
            home.setGuideProgrammes(call.first().toLongLong(), {Programme{QStringLiteral("News"), 1800000000, 1800001800, {}}});
        asked.clear();
        home.setGuideChannels(channels);
        QTest::qWait(50);
        QCOMPARE(asked.count(), 0);
    }
};

static RegisterTest<HomePageTest> registerHomePageTest;

#include "test_home.moc"
