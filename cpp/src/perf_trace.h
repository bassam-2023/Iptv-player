#pragma once
// Opt-in startup marks for the perf harnesses.
//
// Off unless IPTV_PERF_TRACE=<file> is set: mark() then appends one JSON line
// {"m": name, "t": epoch seconds} per call, so a harness can time the exe from the outside.
// IPTV_PERF_HIDDEN=1 keeps every window invisible, skips the update check and turns anything
// that would ask the user a question into a log line.

class QWidget;

namespace perf_trace {

void mark(const char *name, bool once = true);
bool enabled();  // IPTV_PERF_TRACE is set
bool hidden();
void hide(QWidget *widget);  // invisible, click-through, never activated, still really exposed

}  // namespace perf_trace
