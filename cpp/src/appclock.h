#pragma once
// The wall clock the UI reads. Only the photograph bench stops it, at the moment the reference pictures were taken, so the
// Guide's now line, "5m ago" and "18 min left" are the same in every run.

#include <QDateTime>

namespace appclock {

double now();          // seconds since the epoch, as time.time()
qint64 nowSecs();      // the same, whole seconds
QDateTime nowLocal();  // local time, as datetime.now()
void freezeForTests(double epoch);

}  // namespace appclock
