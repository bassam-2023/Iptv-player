// Runs every test object. Hidden: the tests never show a window or a dialog.

#include "crash_handler.h"
#include "tests.h"
#include "ui/theme.h"

#include <QApplication>
#include <QFile>
#include <QTemporaryDir>
#include <QTest>

#include <windows.h>

#include <cstdio>

int compatMode(int argc, char **argv);  // compat_modes.cpp

// What libmpv's LuaJIT does several times per channel load, handled by its own frame.
static void raiseBenignException()
{
    __try {
        RaiseException(0xE24C4A02, 0, 0, nullptr);
    } __except (EXCEPTION_EXECUTE_HANDLER) {
    }
}

// Child modes for test_crash_handler.cpp: run in their own process, so a crash is only theirs.
static int childMode(int argc, char **argv)
{
    if (argc < 3)
        return -1;
    const QByteArray mode(argv[1]);
    if (mode == "--crash-now") {
        crash_handler::install(QString::fromLocal8Bit(argv[2]));
        Sleep(200);  // the background thread loads dbghelp
        volatile int *nothing = nullptr;
        *nothing = 1;
        return 0;
    }
    if (mode == "--benign-seh") {
        crash_handler::install(QString::fromLocal8Bit(argv[2]));
        Sleep(200);
        raiseBenignException();
        return 7;
    }
    return -1;
}

int main(int argc, char **argv)
{
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    const int child = childMode(argc, argv);
    if (child != -1)
        return child;
    const int compat = compatMode(argc, argv);
    if (compat != -1)
        return compat;
    qputenv("QT_QPA_PLATFORM", "offscreen");
    QApplication app(argc, argv);
    theme::setAccent(QStringLiteral("violet"));
    // Each object's report goes to its own file, because -o only ever holds the last one, and
    // failures are collected on stdout so a CI log shows them.
    QTemporaryDir reports;
    int failed = 0;
    for (const auto &make : testFactories()) {
        std::unique_ptr<QObject> test = make();
        const QString report = reports.filePath(QString::fromLatin1(test->metaObject()->className()) + QLatin1String(".txt"));
        failed += QTest::qExec(test.get(), {QString::fromLocal8Bit(argv[0]), QStringLiteral("-o"), report + QLatin1String(",txt")});
        QFile file(report);
        if (file.open(QIODevice::ReadOnly)) {
            const QList<QByteArray> lines = file.readAll().split('\n');
            for (qsizetype i = 0; i < lines.size(); ++i) {
                const QByteArray &line = lines[i];
                if (line.startsWith("FAIL!") || line.startsWith("XPASS") || line.startsWith("QFATAL") || line.startsWith("Totals")
                    || line.contains("   Actual") || line.contains("   Expected") || line.contains(": failure location"))
                    printf("%s%s\n", line.startsWith("Totals") ? "" : "  ", line.trimmed().constData());
                if (line.startsWith("Totals"))
                    printf("  (%s)\n", test->metaObject()->className());
            }
        }
        fflush(stdout);
    }
    printf("%zu test objects, %d failed\n", testFactories().size(), failed);
    fflush(stdout);
    if (testFactories().empty())
        return 2;  // an empty run must not look like a pass
    return failed == 0 ? 0 : 1;
}
