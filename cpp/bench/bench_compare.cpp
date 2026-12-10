// Pixel comparison of two folders of PNGs: a committed reference (tests/reference) and a fresh run. The picture checks
// (tests/compat/app_shots.py, widget_shots.py) call it, so they need nothing but this bench and Python's standard library.
//
//   iptv_bench compare REF_DIR NEW_DIR [--alpha] [--noise N] [--noisy NAME,NAME] [--report DIR]
//
// Every PNG in either folder must be in both, at the same size. A picture passes if it is identical, or if no channel differs by
// more than N levels out of 255 (default 0) and, when --noisy is given, its name (without .png) is in that list: a reference
// recorded twice from the same code differs in those states only. --alpha compares the alpha channel too. --report writes, for
// each picture that fails, the reference, the new picture and a map of the differing pixels. Exits 0 if every picture passes.

#include <QCoreApplication>
#include <QDir>
#include <QImage>
#include <QSet>
#include <QStringList>

#include <algorithm>
#include <cstdio>
#include <cstdlib>

namespace {

QString argValue(int argc, char **argv, const char *name, const QString &fallback)
{
    for (int i = 4; i + 1 < argc; ++i)
        if (qstrcmp(argv[i], name) == 0)
            return QString::fromLocal8Bit(argv[i + 1]);
    return fallback;
}

bool hasFlag(int argc, char **argv, const char *name)
{
    for (int i = 4; i < argc; ++i)
        if (qstrcmp(argv[i], name) == 0)
            return true;
    return false;
}

}  // namespace

int benchCompare(int argc, char **argv)
{
    if (argc < 4) {
        fputs("usage: iptv_bench compare REF_DIR NEW_DIR [--alpha] [--noise N] [--noisy NAME,NAME] [--report DIR]\n", stderr);
        return 64;
    }
    QCoreApplication app(argc, argv);
    const QDir ref(QString::fromLocal8Bit(argv[2]));
    const QDir fresh(QString::fromLocal8Bit(argv[3]));
    const bool alpha = hasFlag(argc, argv, "--alpha");
    const int noise = argValue(argc, argv, "--noise", QStringLiteral("0")).toInt();
    const QString noisyArg = argValue(argc, argv, "--noisy", {});
    const QStringList noisyList = noisyArg.split(QLatin1Char(','), Qt::SkipEmptyParts);
    const QSet<QString> noisy(noisyList.begin(), noisyList.end());
    const QString report = argValue(argc, argv, "--report", {});
    if (!report.isEmpty())
        QDir().mkpath(report);

    const QStringList filter{QStringLiteral("*.png")};
    const QStringList refNames = ref.entryList(filter, QDir::Files, QDir::Name);
    const QStringList newNames = fresh.entryList(filter, QDir::Files, QDir::Name);
    int failed = 0;
    if (refNames.isEmpty()) {
        printf("FAIL  no reference pictures in %s\n", qPrintable(ref.absolutePath()));
        ++failed;
    }
    for (const QString &name : newNames)
        if (!refNames.contains(name)) {
            printf("FAIL  %s: no reference picture\n", qPrintable(name));
            ++failed;
        }
    const QImage::Format format = alpha ? QImage::Format_ARGB32 : QImage::Format_RGB32;
    const int channels = alpha ? 4 : 3;  // RGB32's fourth byte is always 0xff
    for (const QString &name : refNames) {
        const QString state = name.chopped(4);
        if (!newNames.contains(name)) {
            printf("FAIL  %s: missing from the new run\n", qPrintable(name));
            ++failed;
            continue;
        }
        const QImage a = QImage(ref.filePath(name)).convertToFormat(format);
        const QImage b = QImage(fresh.filePath(name)).convertToFormat(format);
        if (a.isNull() || b.isNull() || a.size() != b.size()) {
            printf("FAIL  %s: size %dx%d vs %dx%d\n", qPrintable(name), a.width(), a.height(), b.width(), b.height());
            ++failed;
            continue;
        }
        if (a == b) {
            printf("ok    %s: identical\n", qPrintable(name));
            continue;
        }
        qint64 differing = 0;
        int worst = 0;
        int left = a.width(), top = a.height(), right = -1, bottom = -1;
        QImage map(a.size(), QImage::Format_RGB32);
        map.fill(Qt::black);
        for (int y = 0; y < a.height(); ++y) {
            const uchar *la = a.constScanLine(y);
            const uchar *lb = b.constScanLine(y);
            for (int x = 0; x < a.width(); ++x) {
                int d = 0;
                for (int c = 0; c < channels; ++c)
                    d = std::max(d, std::abs(int(la[x * 4 + c]) - int(lb[x * 4 + c])));
                if (d == 0)
                    continue;
                ++differing;
                worst = std::max(worst, d);
                left = std::min(left, x);
                right = std::max(right, x);
                top = std::min(top, y);
                bottom = std::max(bottom, y);
                map.setPixel(x, y, qRgb(255, std::min(255, d * 8), 0));
            }
        }
        const bool ok = worst <= noise && (noisy.isEmpty() || noisy.contains(state));
        printf("%s %s: %lld px differ in (%d, %d, %d, %d), worst channel difference %d%s\n", ok ? "ok   " : "FAIL ", qPrintable(name),
               differing, left, top, right, bottom, worst, ok ? " (within the reference's own noise)" : "");
        if (!ok) {
            ++failed;
            if (!report.isEmpty()) {
                a.save(report + QStringLiteral("/reference_") + name);
                b.save(report + QStringLiteral("/new_") + name);
                map.save(report + QStringLiteral("/diff_") + name);
            }
        }
    }
    if (failed)
        printf("FAILED: %d\n", failed);
    else
        puts("ALL OK");
    fflush(stdout);
    return failed ? 1 : 0;
}
