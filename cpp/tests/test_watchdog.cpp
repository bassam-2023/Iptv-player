// The watchdog against the Python one, tick by tick: tests/fixtures/watchdog.json holds the same
// scenarios as the Python app's watchdog ran them, every signal, reload and state.

#include "player/controller.h"
#include "player/watchdog.h"
#include "tests.h"

#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QTest>

namespace {

std::optional<double> optionalNumber(const QJsonValue &value)
{
    return value.isDouble() ? std::optional<double>(value.toDouble()) : std::nullopt;
}

}  // namespace

class TestWatchdog : public QObject {
    Q_OBJECT
private slots:
    void matchesPython_data()
    {
        QTest::addColumn<QJsonObject>("scenario");
        QFile f(QStringLiteral(IPTV_TEST_FIXTURES "/watchdog.json"));
        QVERIFY(f.open(QIODevice::ReadOnly));
        const QJsonArray scenarios = QJsonDocument::fromJson(f.readAll()).array();
        QVERIFY(scenarios.size() > 20);
        for (const QJsonValue &value : scenarios) {
            const QJsonObject scenario = value.toObject();
            QTest::newRow(scenario[QLatin1String("name")].toString().toUtf8().constData()) << scenario;
        }
    }

    void matchesPython()
    {
        QFETCH(QJsonObject, scenario);
        PlayerProps props;
        bool paused = false;
        double clock = 1000.0;
        QStringList events;
        int reloads = 0;
        ReconnectWatchdog::Options options;
        options.maxAttempts = scenario[QLatin1String("max_attempts")].toInt(7);
        ReconnectWatchdog watchdog(
            [&props] { return props; },
            [&] {
                ++reloads;
                events << QStringLiteral("reload");
            },
            [&paused] { return paused; }, options);
        watchdog.setClockForTests([&clock] { return clock; });
        connect(&watchdog, &ReconnectWatchdog::reconnecting, this, [&](int attempt) { events << QStringLiteral("reconnecting:%1").arg(attempt); });
        connect(&watchdog, &ReconnectWatchdog::recovered, this, [&] { events << QStringLiteral("recovered"); });
        connect(&watchdog, &ReconnectWatchdog::failed, this, [&] { events << QStringLiteral("failed"); });
        connect(&watchdog, &ReconnectWatchdog::unhealthy, this, [&] { events << QStringLiteral("unhealthy"); });

        const QJsonArray steps = scenario[QLatin1String("steps")].toArray();
        for (qsizetype i = 0; i < steps.size(); ++i) {
            const QJsonObject step = steps[i].toObject();
            const QString action = step[QLatin1String("do")].toString();
            if (action == QLatin1String("start")) {
                watchdog.start();
            } else if (action == QLatin1String("stop")) {
                watchdog.stop();
            } else if (action == QLatin1String("reset")) {
                watchdog.reset();
            } else if (action == QLatin1String("ended")) {
                watchdog.notifyEnded();
            } else {
                props.timePos = optionalNumber(step[QLatin1String("pos")]);
                props.eofReached = step[QLatin1String("eof")].toBool();
                props.coreIdle = step[QLatin1String("idle")].toBool();
                props.pausedForCache = step[QLatin1String("pfc")].toBool();
                props.cacheDuration = optionalNumber(step[QLatin1String("cache")]);
                paused = step[QLatin1String("paused")].toBool();
                clock = step[QLatin1String("t")].toDouble();
                watchdog.tick();
            }
            const QString state = QStringLiteral("%1 %2 %3").arg(QString::number(watchdog.enabled()), QString::number(watchdog.isReconnecting()),
                                                                 QString::number(watchdog.gaveUp()));
            const QString expected = step[QLatin1String("state")].toString();
            if (state != expected)
                QFAIL(qPrintable(QStringLiteral("state at step %1: %2, Python has %3").arg(QString::number(i), state, expected)));
        }
        QStringList expected;
        const QJsonArray events2 = scenario[QLatin1String("events")].toArray();
        for (const QJsonValue &e : events2)
            expected << e.toString();
        QCOMPARE(events, expected);
    }

    void loadErrorsMatchPython()
    {
        QFile f(QStringLiteral(IPTV_TEST_FIXTURES "/load_errors.json"));
        QVERIFY(f.open(QIODevice::ReadOnly));
        const QJsonArray rows = QJsonDocument::fromJson(f.readAll()).array();
        QVERIFY(rows.size() > 8);
        for (const QJsonValue &value : rows) {
            const QJsonObject row = value.toObject();
            QCOMPARE(describeLoadError(row[QLatin1String("error")].toString(), row[QLatin1String("hint")].toString()),
                     row[QLatin1String("text")].toString());
        }
    }

    void neverRequestsARiskyOption()
    {
        config::PlayerPrefs prefs;
        prefs.hwdec = QStringLiteral("auto-copy");
        const MpvOptions options = buildMpvOptions(prefs);
        for (const auto &[key, value] : options) {
            if (key == "hwdec")
                QCOMPARE(value, QByteArray("nvdec"));
            QVERIFY2(!value.contains("reconnect_streamed"), "reconnect_streamed causes the plays-old-content-then-loops bug");
        }
    }
};

static RegisterTest<TestWatchdog> registerWatchdog;

#include "test_watchdog.moc"
