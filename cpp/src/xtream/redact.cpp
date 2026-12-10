#include "xtream/redact.h"

#include <QRegularExpression>

namespace xtream {

QString redact(const QString &text)
{
    static const QRegularExpression query(QStringLiteral("(?i)((?:username|user|password|pass|pwd)=)[^&\\s'\"<>]+"));
    static const QRegularExpression path(QStringLiteral("(?i)(/(?:live|movie|series|timeshift)/)[^/\\s'\"<>]+/[^/\\s'\"<>]+/"));
    QString out = text;
    out.replace(query, QStringLiteral("\\1***"));
    out.replace(path, QStringLiteral("\\1***/***/"));
    return out;
}

}  // namespace xtream
