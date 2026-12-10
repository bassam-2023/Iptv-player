// Credentials must never reach a log line, in any of the forms mpv and the client produce them.

#include "tests.h"
#include "xtream/redact.h"

#include <QTest>

class TestRedact : public QObject {
    Q_OBJECT
private slots:
    void masksCredentials_data()
    {
        QTest::addColumn<QString>("in");
        QTest::addColumn<QString>("out");
        QTest::newRow("api query") << QStringLiteral("GET http://h/player_api.php?username=me&password=s3cret&action=x")
                                   << QStringLiteral("GET http://h/player_api.php?username=***&password=***&action=x");
        QTest::newRow("stream path") << QStringLiteral("[ffmpeg] http://h:80/live/me/s3cret/123.ts failed")
                                     << QStringLiteral("[ffmpeg] http://h:80/live/***/***/123.ts failed");
        QTest::newRow("upper case") << QStringLiteral("PASSWORD=abc&User=def") << QStringLiteral("PASSWORD=***&User=***");
        QTest::newRow("quoted url") << QStringLiteral("'http://h/live/a/b/1.ts'") << QStringLiteral("'http://h/live/***/***/1.ts'");
        QTest::newRow("nothing to mask") << QStringLiteral("Loading channel 12") << QStringLiteral("Loading channel 12");
    }
    void masksCredentials()
    {
        QFETCH(QString, in);
        QFETCH(QString, out);
        QCOMPARE(xtream::redact(in), out);
    }
};

static RegisterTest<TestRedact> registerRedact;

#include "test_logging.moc"
