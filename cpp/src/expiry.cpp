#include "expiry.h"

#include "appclock.h"
#include "jsonutil.h"

#include <QLocale>
#include <QTimeZone>

namespace expiry {

std::optional<qint64> timestamp(const QJsonValue &exp)
{
    if (exp.isNull() || exp.isUndefined())
        return std::nullopt;
    const std::optional<qint64> when = jsonutil::toInt(exp);
    if (!when || *when <= 0)
        return std::nullopt;
    return when;
}

int daysLeft(qint64 when, const QDateTime &now)
{
    if (when <= now.toSecsSinceEpoch())
        return -1;
    return static_cast<int>(now.date().daysTo(QDateTime::fromSecsSinceEpoch(when, now.timeZone()).date()));
}

std::optional<int> daysLeft(const QJsonValue &exp)
{
    const std::optional<qint64> when = timestamp(exp);
    if (!when)
        return std::nullopt;
    return daysLeft(*when, appclock::nowLocal());
}

std::optional<Warning> startWarning(const QString &name, qint64 when, const QDateTime &now)
{
    const int days = daysLeft(when, now);
    if (days > WARN_DAYS)
        return std::nullopt;
    const QLocale english(QLocale::English);
    const QDateTime at = QDateTime::fromSecsSinceEpoch(when, now.timeZone());
    const QString date = english.toString(at, QStringLiteral("d MMM yyyy"));
    const QString time = english.toString(at, QStringLiteral("HH:mm"));
    // One multi-argument arg() each: a name with "%1" in it must stay as it is.
    Warning w{QStringLiteral("Your subscription ends soon"), {}};
    if (days < 0) {
        w.title = QStringLiteral("Your subscription has ended");
        w.text = QStringLiteral("“%1” ended on %2 at %3.").arg(name, date, time);
    } else if (days == 0) {
        w.text = QStringLiteral("“%1” ends today at %2.").arg(name, time);
    } else if (days == 1) {
        w.text = QStringLiteral("“%1” ends tomorrow, %2 at %3.").arg(name, date, time);
    } else {
        w.text = QStringLiteral("“%1” ends in %2 days, on %3 at %4.").arg(name, QString::number(days), date, time);
    }
    w.text += QStringLiteral("\n\nRenew it with your provider to keep watching without a break.");
    return w;
}

}  // namespace expiry
