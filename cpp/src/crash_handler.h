#pragma once
// Writes a minidump for a crash nothing handled.
//
// Uses an unhandled-exception filter only, never a vectored handler: libmpv's LuaJIT raises
// SEH exception 0xE24C4A02 as routine control flow, several per channel load, and those are
// handled inside libmpv, so a filter never sees them. A vectored handler would.

#include <QString>

namespace crash_handler {

void install(const QString &logDir);

}  // namespace crash_handler
