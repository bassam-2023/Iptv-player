#pragma once
// Display-only text helpers. The raw provider string is
// always kept for matching, favorites and URL building.

#include <QString>

#include <optional>

namespace textfmt {

QString cleanName(const QString &text);                 // strip emoji and dingbats, tidy whitespace
QString initials(const QString &name, int maxlen = 3);  // a 2-3 letter call-sign for the placeholder
int hueFor(const QString &name);                        // stable hue, 0-29 or 170-359
std::optional<QString> qualityOf(const QString &name);  // "4k", "hd" or nothing
QString casefold(const QString &text);                  // Python's str.casefold, which folds "ß" to "ss" where Qt doesn't

}  // namespace textfmt
