#include "perf_trace.h"

#include <QByteArray>
#include <QMutex>
#include <QSet>
#include <QWidget>
#include <QtGlobal>

#include <windows.h>

#include <share.h>

#include <cstdio>

namespace perf_trace {

namespace {
const QByteArray kPath = qgetenv("IPTV_PERF_TRACE");
const bool kHidden = qgetenv("IPTV_PERF_HIDDEN") == "1";

double epochSeconds()
{
    FILETIME ft;
    GetSystemTimePreciseAsFileTime(&ft);
    ULARGE_INTEGER t;
    t.LowPart = ft.dwLowDateTime;
    t.HighPart = ft.dwHighDateTime;
    return static_cast<double>(t.QuadPart - 116444736000000000ULL) / 1e7;
}
}  // namespace

void mark(const char *name, bool once)
{
    if (kPath.isEmpty())
        return;
    static QMutex lock;
    QMutexLocker guard(&lock);
    static QSet<QByteArray> seen;
    if (once && seen.contains(name))
        return;
    seen.insert(name);
    // Shared: the bench reads this file while it grows (fopen_s would lock it).
    if (FILE *f = _fsopen(kPath.constData(), "a", _SH_DENYNO)) {
        fprintf(f, "{\"m\": \"%s\", \"t\": %.6f}\n", name, epochSeconds());
        fclose(f);
    }
}

bool enabled()
{
    return !kPath.isEmpty();
}

bool hidden()
{
    return kHidden;
}

void hide(QWidget *widget)
{
    if (!kHidden)
        return;
    // One setWindowFlags call: each flag set separately re-creates the native window.
    widget->setWindowFlags(widget->windowFlags() | Qt::Tool | Qt::WindowTransparentForInput
                           | Qt::WindowStaysOnBottomHint | Qt::WindowDoesNotAcceptFocus);
    widget->setAttribute(Qt::WA_ShowWithoutActivating, true);
    widget->setWindowOpacity(0.0);
}

}  // namespace perf_trace
