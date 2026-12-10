#include "appclock.h"

#include <atomic>
#include <cmath>

namespace appclock {

namespace {
std::atomic<double> g_frozen{-1.0};
}

double now()
{
    const double frozen = g_frozen.load();
    return frozen >= 0 ? frozen : static_cast<double>(QDateTime::currentMSecsSinceEpoch()) / 1000.0;
}

qint64 nowSecs()
{
    return static_cast<qint64>(std::floor(now()));
}

QDateTime nowLocal()
{
    return QDateTime::fromMSecsSinceEpoch(static_cast<qint64>(std::llround(now() * 1000.0)));
}

void freezeForTests(double epoch)
{
    g_frozen.store(epoch);
}

}  // namespace appclock
