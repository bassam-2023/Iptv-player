#pragma once
// When an Xtream account ends: its user_info's exp_date, a Unix timestamp, or null, "" or 0 for one that never does.

#include <QDateTime>
#include <QJsonValue>
#include <QString>

#include <optional>

namespace expiry {

constexpr int WARN_DAYS = 21;  // three weeks or less: the start warns, and the account's days left turn gold

std::optional<qint64> timestamp(const QJsonValue &exp);  // nothing for an account that never ends, or a value that isn't a time
// Calendar days in local time from now's date to the day it ends, so they agree with the date shown beside them: 0 when that's
// today, -1 once the moment has passed.
int daysLeft(qint64 when, const QDateTime &now);
std::optional<int> daysLeft(const QJsonValue &exp);  // on appclock's now; nothing when it never ends

// The start's message about a subscription that ends at `when`, for the playlist `name`: nothing with more than WARN_DAYS left.
struct Warning {
    QString title;
    QString text;
};
std::optional<Warning> startWarning(const QString &name, qint64 when, const QDateTime &now);

}  // namespace expiry
