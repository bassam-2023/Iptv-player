#pragma once

#include <QString>

namespace xtream {

// text with Xtream credentials masked, in both the query form (password=...) and the stream-URL
// path form (/live/<user>/<pass>/123.ts). Safe to call on any log line.
QString redact(const QString &text);

}  // namespace xtream
