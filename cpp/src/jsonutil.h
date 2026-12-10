#pragma once
// JSON the way the Python side reads and writes it: any top-level value, Python's truthiness and
// str(), and json.dumps(indent=2, ensure_ascii=False) output.

#include <QByteArray>
#include <QJsonValue>
#include <QString>

#include <optional>

namespace jsonutil {

// Any JSON value, including a bare null or number, which QJsonDocument refuses on its own.
// False if the text isn't JSON.
bool parse(const QByteArray &text, QJsonValue *out);

bool isValidUtf8(const QByteArray &text);

bool truthy(const QJsonValue &value);                    // Python's bool(value)
QString str(const QJsonValue &value);                    // Python's str(value)
QString strOr(const QJsonValue &value, const QString &fallback);  // str(value or fallback)
std::optional<qint64> toInt(const QJsonValue &value);    // Python's int(value), nothing on a TypeError or ValueError

QByteArray dumps(const QJsonValue &value);               // two spaces, UTF-8, ending in a newline

}  // namespace jsonutil
