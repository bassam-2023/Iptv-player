// A real crash leaves a minidump, and libmpv's routine LuaJIT exception doesn't count as one.

#include "tests.h"

#include <QCoreApplication>
#include <QDir>
#include <QFile>
#include <QProcess>
#include <QTemporaryDir>
#include <QTest>

class TestCrashHandler : public QObject {
    Q_OBJECT
private slots:
    void crashWritesMinidump()
    {
#ifdef __SANITIZE_ADDRESS__
        QSKIP("AddressSanitizer catches the deliberate crash before the filter does");
#endif
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        QProcess child;
        child.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--crash-now"), QDir::toNativeSeparators(dir.path())});
        QVERIFY(child.waitForFinished(30000));
        QCOMPARE(static_cast<quint32>(child.exitCode()), 0xC0000005u);
        const QStringList dumps = QDir(dir.path()).entryList({QStringLiteral("crash-*.dmp")}, QDir::Files);
        QCOMPARE(dumps.size(), 1);
        QVERIFY(QFileInfo(QDir(dir.path()).filePath(dumps[0])).size() > 1000);
        QFile log(QDir(dir.path()).filePath(QStringLiteral("crash.log")));
        QVERIFY(log.open(QIODevice::ReadOnly));
        const QByteArray text = log.readAll();
        QVERIFY(text.contains("0xC0000005"));
        QVERIFY(text.contains(".dmp"));
    }

    void luaJitExceptionIsNotACrash()
    {
        QTemporaryDir dir;
        QVERIFY(dir.isValid());
        QProcess child;
        child.start(QCoreApplication::applicationFilePath(), {QStringLiteral("--benign-seh"), QDir::toNativeSeparators(dir.path())});
        QVERIFY(child.waitForFinished(30000));
        QCOMPARE(child.exitCode(), 7);
        QVERIFY(QDir(dir.path()).entryList({QStringLiteral("crash*")}, QDir::Files).isEmpty());
    }
};

static RegisterTest<TestCrashHandler> registerCrashHandler;

#include "test_crash_handler.moc"
