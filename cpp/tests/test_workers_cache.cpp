// Background work and the image cache.

#include "tests.h"
#include "ui/image_cache.h"
#include "ui/textfmt.h"
#include "ui/workers.h"

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDateTime>
#include <QDir>
#include <QElapsedTimer>
#include <QFile>
#include <QImage>
#include <QMutex>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QScopeGuard>
#include <QSemaphore>
#include <QTemporaryDir>
#include <QTest>
#include <QThread>

#include <windows.h>

#include <atomic>
#include <stdexcept>

class TestWorkers : public QObject {
    Q_OBJECT
private slots:
    void resultArrivesOnTheGuiThread()
    {
        QObject context;
        QThread *worker = nullptr;
        QThread *delivery = nullptr;
        int value = 0;
        workers::runAsync(
            &context,
            [&worker] {
                worker = QThread::currentThread();
                return 41 + 1;
            },
            [&](int v) {
                value = v;
                delivery = QThread::currentThread();
            },
            [](const std::exception_ptr &) { QFAIL("no error expected"); });
        QTRY_COMPARE(value, 42);
        QVERIFY(worker != QThread::currentThread());
        QCOMPARE(delivery, QThread::currentThread());
    }

    void errorArrives()
    {
        QObject context;
        QString message;
        workers::runAsync(
            &context, []() -> int { throw std::runtime_error("boom"); }, [](int) { QFAIL("no result expected"); },
            [&](const std::exception_ptr &error) {
                try {
                    std::rethrow_exception(error);
                } catch (const std::exception &e) {
                    message = QString::fromUtf8(e.what());
                }
            });
        QTRY_COMPARE(message, QStringLiteral("boom"));
    }

    void destroyedContextDropsTheResult()
    {
        std::atomic<bool> ran{false};
        bool delivered = false;
        {
            QObject context;
            workers::runAsync(
                &context,
                [&ran] {
                    QThread::msleep(50);
                    ran = true;
                },
                [&delivered] { delivered = true; }, [](const std::exception_ptr &) {});
        }
        QTRY_VERIFY(ran.load());
        QTest::qWait(50);
        QVERIFY(!delivered);
    }

    void imageQueueClears()
    {
        QObject context;
        // Fill all six image threads, then queue more.
        QSemaphore hold;
        std::atomic<int> started{0};
        std::atomic<int> finished{0};
        const auto block = [&] {
            ++started;
            hold.acquire();
            ++finished;
        };
        for (int i = 0; i < 6; ++i)
            workers::runAsync(&context, block, [] {}, [](const std::exception_ptr &) {}, workers::Pool::Image);
        QTRY_COMPARE(started.load(), 6);
        std::atomic<int> queuedRan{0};
        for (int i = 0; i < 20; ++i)
            workers::runAsync(&context, [&queuedRan] { ++queuedRan; }, [] {}, [](const std::exception_ptr &) {}, workers::Pool::Image);
        workers::clearImageQueue();
        hold.release(6);
        QTRY_COMPARE(finished.load(), 6);
        QTest::qWait(50);
        QCOMPARE(queuedRan.load(), 0);
    }

    void promoteRunsFirst()
    {
        QObject context;
        QSemaphore hold;
        std::atomic<int> started{0};
        const auto block = [&] {
            ++started;
            hold.acquire();
        };
        for (int i = 0; i < 6; ++i)
            workers::runAsync(&context, block, [] {}, [](const std::exception_ptr &) {}, workers::Pool::Image);
        QTRY_COMPARE(started.load(), 6);
        QList<int> order;
        QMutex lock;
        const auto record = [&](int n) {
            return [&, n] {
                QMutexLocker guard(&lock);
                order << n;
            };
        };
        workers::runAsync(&context, record(1), [] {}, [](const std::exception_ptr &) {}, workers::Pool::Image);
        const workers::JobId second = workers::runAsync(&context, record(2), [] {}, [](const std::exception_ptr &) {}, workers::Pool::Image);
        workers::promote(second, 5);
        // One worker free at a time: with two, the second job's start can overtake the first's on the way to the lock. That worker then
        // takes the other job too, so both are recorded, in the order they started. The rest are let go whatever this finds: a
        // worker left blocked on this semaphore would hang the program's exit.
        hold.release(1);
        const auto recorded = [&] {
            QMutexLocker guard(&lock);
            return order;
        };
        const auto finishWhenDone = qScopeGuard([&] {
            hold.release(5);
            QTest::qWait(50);
        });
        QTRY_COMPARE(recorded().size(), 2);
        QCOMPARE(recorded().at(0), 2);
    }
};

class TestImageCache : public QObject {
    Q_OBJECT
private:
    std::unique_ptr<QTemporaryDir> m_tmp;

    static QString pathOf(const QString &url, int edge)
    {
        const QByteArray key = (url + QLatin1Char('@') + QString::number(edge)).toUtf8();
        return image_cache::cacheDir() + QLatin1Char('/')
            + QString::fromLatin1(QCryptographicHash::hash(key, QCryptographicHash::Sha1).toHex()) + QLatin1String(".img");
    }

    static void age(const QString &path, qint64 seconds)
    {
        QFile f(path);
        QVERIFY(f.open(QIODevice::ReadWrite));
        QVERIFY(f.setFileTime(QDateTime::currentDateTime().addSecs(-seconds), QFileDevice::FileModificationTime));
    }

private slots:
    void initTestCase()
    {
        // cacheDir() is fixed on first use, so this object owns its location for the whole run.
        m_tmp = std::make_unique<QTemporaryDir>();
        QVERIFY(m_tmp->isValid());
        qputenv("LOCALAPPDATA", QDir::toNativeSeparators(m_tmp->path()).toLocal8Bit());
        QVERIFY(image_cache::cacheDir().startsWith(QDir::fromNativeSeparators(m_tmp->path())));
    }

    void missThenHit()
    {
        const QString url = QStringLiteral("http://x/a.png");
        QVERIFY(!image_cache::load(url, 76));
        QImage image(10, 10, QImage::Format_RGB32);
        image.fill(Qt::red);
        image_cache::store(url, 76, image);
        const auto loaded = image_cache::load(url, 76);
        QVERIFY(loaded);
        QCOMPARE(loaded->size(), QSize(10, 10));
        QVERIFY(!image_cache::load(url, 200));  // another size is another entry
    }

    void keepsOriginalBytes()
    {
        QImage image(4, 4, QImage::Format_ARGB32);
        image.fill(Qt::transparent);
        const QByteArray original = "not really decoded here";
        image_cache::store(QStringLiteral("http://x/o.png"), 76, image, original);
        QFile f(pathOf(QStringLiteral("http://x/o.png"), 76));
        QVERIFY(f.open(QIODevice::ReadOnly));
        QCOMPARE(f.readAll(), original);
    }

    void transparencyIsPng_opaqueIsJpeg()
    {
        QImage clear(8, 8, QImage::Format_ARGB32);
        clear.fill(Qt::transparent);
        image_cache::store(QStringLiteral("http://x/t"), 76, clear);
        QFile t(pathOf(QStringLiteral("http://x/t"), 76));
        QVERIFY(t.open(QIODevice::ReadOnly));
        QVERIFY(t.readAll().startsWith("\x89PNG"));
        QImage solid(8, 8, QImage::Format_ARGB32);
        solid.fill(Qt::blue);
        image_cache::store(QStringLiteral("http://x/s"), 76, solid);
        QFile s(pathOf(QStringLiteral("http://x/s"), 76));
        QVERIFY(s.open(QIODevice::ReadOnly));
        QVERIFY(s.readAll().startsWith("\xFF\xD8"));
    }

    void corruptIsDeleted()
    {
        const QString url = QStringLiteral("http://x/bad");
        QImage image(4, 4, QImage::Format_RGB32);
        image_cache::store(url, 76, image);
        const QString path = pathOf(url, 76);
        QFile f(path);
        QVERIFY(f.open(QIODevice::WriteOnly | QIODevice::Truncate));
        f.write("garbage");
        f.close();
        QVERIFY(!image_cache::load(url, 76));
        QVERIFY(!QFile::exists(path));
    }

    void staleIsAMiss()
    {
        const QString url = QStringLiteral("http://x/old");
        QImage image(4, 4, QImage::Format_RGB32);
        image_cache::store(url, 76, image);
        age(pathOf(url, 76), 15 * 86400);
        QVERIFY(!image_cache::load(url, 76));
    }

    void trimDropsOldestAndLeftovers()
    {
        QImage image(4, 4, QImage::Format_RGB32);
        for (int i = 0; i < 6; ++i) {
            const QString url = QStringLiteral("http://x/trim%1").arg(i);
            image_cache::store(url, 76, image);
            age(pathOf(url, 76), 1000 - i * 100);
        }
        QFile tmp(image_cache::cacheDir() + QStringLiteral("/left.tmp"));
        QVERIFY(tmp.open(QIODevice::WriteOnly));
        tmp.close();
        age(tmp.fileName(), 7200);
        image_cache::trim(1);  // far under what's there: everything goes but what fits
        QVERIFY(!QFile::exists(tmp.fileName()));
        QVERIFY(!QFile::exists(pathOf(QStringLiteral("http://x/trim0"), 76)));
        QVERIFY(QDir(image_cache::cacheDir()).entryList({QStringLiteral("*.img")}, QDir::Files).size() <= 1);
    }
};

class TestTextFmt : public QObject {
    Q_OBJECT
private slots:
    // The same names through the Python app's textfmt: tests/fixtures/textfmt.json.
    void matchesPython()
    {
        QFile f(QStringLiteral(IPTV_TEST_FIXTURES "/textfmt.json"));
        QVERIFY(f.open(QIODevice::ReadOnly));
        const QJsonArray rows = QJsonDocument::fromJson(f.readAll()).array();
        QVERIFY(rows.size() > 20);
        for (const QJsonValue &value : rows) {
            const QJsonObject row = value.toObject();
            const QString name = row[QLatin1String("name")].toString();
            QCOMPARE(textfmt::cleanName(name), row[QLatin1String("clean")].toString());
            QCOMPARE(textfmt::initials(name), row[QLatin1String("initials")].toString());
            QCOMPARE(textfmt::hueFor(name), row[QLatin1String("hue")].toInt());
            const QJsonValue quality = row[QLatin1String("quality")];
            const std::optional<QString> mine = textfmt::qualityOf(name);
            QCOMPARE(mine.has_value(), !quality.isNull());
            if (mine)
                QCOMPARE(*mine, quality.toString());
        }
    }
};

static RegisterTest<TestWorkers> registerWorkers;
static RegisterTest<TestImageCache> registerImageCache;
static RegisterTest<TestTextFmt> registerTextFmt;

#include "test_workers_cache.moc"
