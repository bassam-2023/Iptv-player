// The Xtream client against a small programmable HTTP server: every error class, retries, proxy
// settings, and no credentials in any message or log line.

#include "stub_server.h"
#include "tests.h"
#include "xtream/client.h"

#include <QCoreApplication>
#include <QElapsedTimer>
#include <QHash>
#include <QJsonDocument>
#include <QLoggingCategory>
#include <QMutex>
#include <QPointer>
#include <QTcpServer>
#include <QTcpSocket>
#include <QTest>
#include <QThread>
#include <QTimer>
#include <QUrl>
#include <QUrlQuery>

#include <atomic>
#include <functional>

using namespace xtream;

namespace {

const auto kUser = QStringLiteral("us3r@name+x");
const auto kPass = QStringLiteral("p4ss w&rd/é");

Answer json(const char *text, int status = 200)
{
    Answer a;
    a.status = status;
    a.body = text;
    return a;
}

// What this file's client has logged. Debug lines included, which carry the most detail.
QMutex g_logLock;
QStringList g_log;
void captureLog(QtMsgType, const QMessageLogContext &, const QString &message)
{
    QMutexLocker guard(&g_logLock);
    g_log << message;
}

template <class E>
QString messageOf(const std::function<void()> &call, bool *right)
{
    try {
        call();
    } catch (const E &e) {
        *right = true;
        return e.message();
    } catch (const XtreamError &e) {
        *right = false;
        return QStringLiteral("wrong class: ") + e.message();
    }
    *right = false;
    return QStringLiteral("no error");
}

}  // namespace

class TestClient : public QObject {
    Q_OBJECT
private:
    std::unique_ptr<StubServer> m_stub;
    QtMessageHandler m_oldHandler = nullptr;

    XtreamClient client(double timeout = 3.0) { return XtreamClient(m_stub->base(), kUser, kPass, timeout); }

    void noCredentials(const QString &text)
    {
        QVERIFY2(!text.contains(kUser), qPrintable(text));
        QVERIFY2(!text.contains(kPass), qPrintable(text));
        QVERIFY2(!text.contains(QString::fromLatin1(QUrl::toPercentEncoding(kUser))), qPrintable(text));
        QVERIFY2(!text.contains(QString::fromLatin1(QUrl::toPercentEncoding(kPass))), qPrintable(text));
    }

private slots:
    void initTestCase()
    {
        m_stub = std::make_unique<StubServer>();
        QLoggingCategory::setFilterRules(QStringLiteral("iptv_player.*.debug=true"));
        m_oldHandler = qInstallMessageHandler(captureLog);
    }
    void cleanupTestCase()
    {
        qInstallMessageHandler(m_oldHandler);
        // Every message every test logged, in one place.
        QMutexLocker guard(&g_logLock);
        QVERIFY(!g_log.isEmpty());
        for (const QString &line : std::as_const(g_log))
            noCredentials(line);
        m_stub.reset();
    }

    void authOk()
    {
        m_stub->setHandler([](const QByteArray &) {
            return json(R"({"user_info": {"auth": 1, "status": "Active", "exp_date": "1893456000", "max_connections": "1"}})");
        });
        XtreamClient c = client();
        const QJsonObject info = c.authenticate();
        QCOMPARE(info.value(QLatin1String("status")).toString(), QStringLiteral("Active"));
        const QUrlQuery query(QUrl(QString::fromLatin1(m_stub->lastTarget())).query());
        QCOMPARE(query.queryItemValue(QStringLiteral("username"), QUrl::FullyDecoded), kUser);
        QCOMPARE(query.queryItemValue(QStringLiteral("password"), QUrl::FullyDecoded), kPass);
        QVERIFY(m_stub->lastTarget().startsWith("/player_api.php?"));
        QVERIFY(m_stub->lastHeaders().toLower().contains("user-agent: mozilla/5.0"));
    }

    void authAnswers_data()
    {
        QTest::addColumn<QByteArray>("body");
        QTest::addColumn<int>("kind");  // 0 AuthError, 1 AccountInactiveError
        QTest::addColumn<QString>("expected");
        const QString notAccepted = QStringLiteral("The provider didn't accept this login — check the username and password.");
        const QString rejected = QStringLiteral("The provider rejected the username or password.");
        QTest::newRow("empty list") << QByteArray("[]") << 0 << notAccepted;
        QTest::newRow("null") << QByteArray("null") << 0 << notAccepted;
        QTest::newRow("auth 0") << QByteArray(R"({"user_info": {"auth": 0}})") << 0 << rejected;
        QTest::newRow("no user_info") << QByteArray(R"({"server_info": {}})") << 0 << rejected;
        QTest::newRow("panel's own message") << QByteArray(R"({"user_info": {"auth": 0, "message": "Banned IP"}})") << 0 << QStringLiteral("Banned IP");
        QTest::newRow("expired") << QByteArray(R"({"user_info": {"auth": 0, "status": "Expired"}})") << 1
                                 << QStringLiteral("Your IPTV subscription is expired. Your username and password are fine — contact your provider to renew or re-enable it.");
        QTest::newRow("disabled auth 1") << QByteArray(R"({"user_info": {"auth": 1, "status": "Disabled"}})") << 1
                                         << QStringLiteral("Your IPTV subscription is disabled. Your username and password are fine — contact your provider to renew or re-enable it.");
    }
    void authAnswers()
    {
        QFETCH(QByteArray, body);
        QFETCH(int, kind);
        QFETCH(QString, expected);
        m_stub->setHandler([body](const QByteArray &) {
            Answer a;
            a.body = body;
            return a;
        });
        XtreamClient c = client();
        bool right = false;
        const QString message = kind == 1 ? messageOf<AccountInactiveError>([&] { c.authenticate(); }, &right)
                                          : messageOf<AuthError>([&] { c.authenticate(); }, &right);
        QVERIFY2(right, qPrintable(message));
        QCOMPARE(message, expected);
        noCredentials(message);
    }

    void statuses_data()
    {
        QTest::addColumn<int>("status");
        QTest::addColumn<QString>("contains");
        QTest::addColumn<QString>("headline");
        QTest::newRow("401") << 401 << QStringLiteral("rejected the username") << QStringLiteral("Sign-in rejected");
        QTest::newRow("403") << 403 << QStringLiteral("refused access (HTTP 403)") << QStringLiteral("The provider has a problem");
        QTest::newRow("404") << 404 << QStringLiteral("no IPTV panel at that address") << QStringLiteral("The provider has a problem");
        QTest::newRow("429") << 429 << QStringLiteral("connection limit is in use") << QStringLiteral("Connection limit reached");
        QTest::newRow("509") << 509 << QStringLiteral("connection limit is in use") << QStringLiteral("Connection limit reached");
        QTest::newRow("512") << 512 << QStringLiteral("connection limit is in use") << QStringLiteral("Connection limit reached");
        QTest::newRow("500") << 500 << QStringLiteral("having trouble (HTTP 500)") << QStringLiteral("The provider has a problem");
        QTest::newRow("418") << 418 << QStringLiteral("returned HTTP 418") << QStringLiteral("The provider has a problem");
    }
    void statuses()
    {
        QFETCH(int, status);
        QFETCH(QString, contains);
        QFETCH(QString, headline);
        m_stub->setHandler([status](const QByteArray &) { return json("{}", status); });
        XtreamClient c = client();
        try {
            c.getCategories();
            QFAIL("no error");
        } catch (const XtreamError &e) {
            QVERIFY2(e.message().contains(contains), qPrintable(e.message()));
            noCredentials(e.message());
            const auto summary = errorSummary(std::current_exception());
            QCOMPARE(summary.first, headline);
            QCOMPARE(summary.second, e.message());
        }
        QCOMPARE(m_stub->requests(), 1);  // 4xx and other 5xx are never retried
    }

    void retriesGatewayErrors()
    {
        std::atomic<int> calls{0};
        m_stub->setHandler([&calls](const QByteArray &) { return ++calls == 1 ? json("{}", 502) : json("[]"); });
        XtreamClient c = client();
        QVERIFY(c.getCategories().isEmpty());
        QCOMPARE(m_stub->requests(), 2);
    }

    void givesUpAfterThreeGatewayErrors()
    {
        m_stub->setHandler([](const QByteArray &) { return json("{}", 503); });
        XtreamClient c = client();
        bool right = false;
        const QString message = messageOf<ProviderServerError>([&] { c.getCategories(); }, &right);
        QVERIFY2(right, qPrintable(message));
        QCOMPARE(m_stub->requests(), 3);
        QVERIFY(message.contains(QLatin1String("HTTP 503")));
    }

    void notJson()
    {
        m_stub->setHandler([](const QByteArray &) { return json("<html>hello</html>"); });
        XtreamClient c = client();
        try {
            c.getCategories();
            QFAIL("no error");
        } catch (const ProviderUnreachableError &) {
            QFAIL("wrong class");
        } catch (const XtreamError &e) {
            QVERIFY2(e.message().contains(QLatin1String("didn't answer like an IPTV panel (HTTP 200, not JSON)")), qPrintable(e.message()));
            QCOMPARE(errorSummary(std::current_exception()).first, QStringLiteral("Unexpected answer from the provider"));
        }
    }

    void latin1BodyStillParses()
    {
        m_stub->setHandler([](const QByteArray &) { return json("[{\"category_id\": 7, \"category_name\": \"Caf\xE9\"}]"); });
        XtreamClient c = client();
        const QList<Category> categories = c.getCategories();
        QCOMPARE(categories.size(), 1);
        QCOMPARE(categories[0].id, QStringLiteral("7"));
    }

    void refused()
    {
        QTcpServer closed;
        QVERIFY(closed.listen(QHostAddress::LocalHost));
        const int port = closed.serverPort();
        closed.close();
        XtreamClient c(QStringLiteral("http://127.0.0.1:%1").arg(port), kUser, kPass, 3.0);
        bool right = false;
        const QString message = messageOf<ProviderUnreachableError>([&] { c.authenticate(); }, &right);
        QVERIFY2(right, qPrintable(message));
        QVERIFY2(message.contains(QLatin1String("refused the connection")), qPrintable(message));
        noCredentials(message);
    }

    void nameNotFound()
    {
        XtreamClient c(QStringLiteral("http://no-such-host.invalid"), kUser, kPass, 3.0);
        bool right = false;
        const QString message = messageOf<ProviderUnreachableError>([&] { c.authenticate(); }, &right);
        QVERIFY2(right, qPrintable(message));
        QVERIFY2(message.contains(QLatin1String("Couldn't find the server 'no-such-host.invalid'")), qPrintable(message));
    }

    void readTimeout()
    {
        m_stub->setHandler([](const QByteArray &) {
            Answer a;
            a.neverAnswer = true;
            return a;
        });
        XtreamClient c = client(1.0);
        QElapsedTimer clock;
        clock.start();
        bool right = false;
        const QString message = messageOf<ProviderUnreachableError>([&] { c.authenticate(); }, &right);
        QVERIFY2(right, qPrintable(message));
        QVERIFY2(message.contains(QLatin1String("connected but didn't answer in time")), qPrintable(message));
        QCOMPARE(m_stub->requests(), 1);  // a read timeout isn't retried
        // WinHTTP runs a short timeout long by a few seconds. The app's real ones are 10 and 15 s.
        QVERIFY2(clock.elapsed() < 6000, qPrintable(QString::number(clock.elapsed())));
    }

    void startupTimeoutOverride()
    {
        m_stub->setHandler([](const QByteArray &) {
            Answer a;
            a.neverAnswer = true;
            return a;
        });
        XtreamClient c = client(30.0);  // far longer than the override
        QElapsedTimer clock;
        clock.start();
        bool right = false;
        messageOf<ProviderUnreachableError>([&] { c.authenticate(XtreamClient::Timeout{1.0, 0.5}); }, &right);
        QVERIFY(right);
        QVERIFY2(clock.elapsed() < 6000, qPrintable(QString::number(clock.elapsed())));
    }

    void tlsToPlainPort()
    {
        m_stub->setHandler([](const QByteArray &) { return json("{}"); });
        XtreamClient c(QStringLiteral("https://127.0.0.1:%1").arg(m_stub->port()), kUser, kPass, 2.0);
        bool right = false;
        const QString message = messageOf<ProviderUnreachableError>([&] { c.authenticate(); }, &right);
        QVERIFY2(right, qPrintable(message));
        noCredentials(message);
    }

    void invalidAddress()
    {
        XtreamClient c(QStringLiteral("ftp://panel.example.com"), kUser, kPass, 2.0);
        bool right = false;
        const QString message = messageOf<ProviderUnreachableError>([&] { c.authenticate(); }, &right);
        QVERIFY2(right, qPrintable(message));
        QVERIFY2(message.contains(QLatin1String("isn't a valid server address")), qPrintable(message));
    }

    void environmentProxy()
    {
        // The stub stands in for the proxy: the request's target becomes the whole URL.
        m_stub->setHandler([](const QByteArray &) { return json("[]"); });
        qputenv("HTTP_PROXY", m_stub->base().toLatin1());
        {
            XtreamClient c(QStringLiteral("http://panel.example.test:8080"), kUser, kPass, 2.0);
            try {
                QVERIFY(c.getCategories().isEmpty());
            } catch (const XtreamError &e) {
                QFAIL(qPrintable(e.message()));
            }
            QVERIFY2(m_stub->lastTarget().startsWith("http://panel.example.test:8080/player_api.php"), m_stub->lastTarget().constData());
        }
        // NO_PROXY bypasses it: the panel below isn't reachable, and the stub sees nothing.
        qputenv("NO_PROXY", "panel.example.test");
        m_stub->setHandler([](const QByteArray &) { return json("[]"); });
        {
            XtreamClient c(QStringLiteral("http://panel.example.test:8080"), kUser, kPass, 1.0);
            bool right = false;
            messageOf<ProviderUnreachableError>([&] { c.getCategories(); }, &right);
            QVERIFY(right);
            QCOMPARE(m_stub->requests(), 0);
        }
        qunsetenv("HTTP_PROXY");
        qunsetenv("NO_PROXY");
    }

    void closeFailsInFlightCalls()
    {
        m_stub->setHandler([](const QByteArray &) {
            Answer a;
            a.neverAnswer = true;
            return a;
        });
        auto session = makeSession();
        XtreamClient c(m_stub->base(), kUser, kPass, 20.0, session);
        QTimer::singleShot(200, QCoreApplication::instance(), [session] { session->close(); });
        QElapsedTimer clock;
        clock.start();
        std::atomic<bool> threw{false};
        QThread *worker = QThread::create([&] {
            try {
                c.authenticate();
            } catch (const ProviderUnreachableError &) {
                threw = true;
            }
        });
        worker->start();
        while (!worker->isFinished() && clock.elapsed() < 5000)
            QCoreApplication::processEvents(QEventLoop::AllEvents, 20);
        QVERIFY(worker->wait(100));
        delete worker;
        QVERIFY(threw);
        QVERIFY(clock.elapsed() < 3000);
    }

    void normalizesHosts_data()
    {
        QTest::addColumn<QString>("in");
        QTest::addColumn<QString>("out");
        QTest::newRow("bare") << QStringLiteral("panel.tv:8080") << QStringLiteral("http://panel.tv:8080");
        QTest::newRow("trims") << QStringLiteral("  http://h/  ") << QStringLiteral("http://h");
        QTest::newRow("pasted api") << QStringLiteral("http://h/player_api.php/") << QStringLiteral("http://h");
        QTest::newRow("pasted query") << QStringLiteral("h:8080/get.php?x=1") << QStringLiteral("http://h:8080");
        QTest::newRow("fragment") << QStringLiteral("http://h/#x") << QStringLiteral("http://h");
        QTest::newRow("case") << QStringLiteral("HTTP://Panel.TV/Path") << QStringLiteral("http://panel.tv/Path");
        QTest::newRow("two pasted") << QStringLiteral("http://h/c/get.php") << QStringLiteral("http://h");
        QTest::newRow("empty") << QStringLiteral("   ") << QString();
    }
    void normalizesHosts()
    {
        QFETCH(QString, in);
        QFETCH(QString, out);
        QCOMPARE(XtreamClient::normalizeHost(in), out);
    }

    void hostProblems()
    {
        QVERIFY(!XtreamClient::hostProblem(QStringLiteral("http://panel.tv:8080")));
        QVERIFY(XtreamClient::hostProblem(QString()));
        QVERIFY(XtreamClient::hostProblem(QStringLiteral("http://panel.tv:notaport"))->contains(QLatin1String("port")));
        QVERIFY(XtreamClient::hostProblem(QStringLiteral("http://panel.tv:70000"))->contains(QLatin1String("port")));
        QVERIFY(XtreamClient::hostProblem(QStringLiteral("http://panel.tv:0"))->contains(QLatin1String("port")));
        QVERIFY(XtreamClient::hostProblem(QStringLiteral("ftp://panel.tv"))->contains(QLatin1String("must start with")));
        QVERIFY(XtreamClient::hostProblem(QStringLiteral("http://pan el"))->contains(QLatin1String("doesn't look like")));
    }

    void streamUrls()
    {
        XtreamClient c(QStringLiteral("http://h:80"), kUser, kPass);
        Stream s;
        s.id = 123;
        const QString encoded = QStringLiteral("http://h:80/live/us3r%40name%2Bx/p4ss%20w%26rd%2F%C3%A9/123.");
        QCOMPARE(c.buildUrl(s), encoded + QLatin1String("ts"));
        QCOMPARE(c.buildUrl(s, QStringLiteral(".M3U8")), encoded + QLatin1String("m3u8"));
        QCOMPARE(c.buildUrl(s, QStringLiteral("mkv")), encoded + QLatin1String("ts"));
        QCOMPARE(c.displayHost(), QStringLiteral("h:80"));
    }

    void redactsWhatMpvLogs()
    {
        XtreamClient c(QStringLiteral("http://h:80"), kUser, kPass);
        Stream s;
        s.id = 5;
        noCredentials(redact(c.buildUrl(s)));
    }
};

static RegisterTest<TestClient> registerClient;

#include "test_client.moc"
