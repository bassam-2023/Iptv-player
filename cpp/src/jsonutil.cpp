#include "jsonutil.h"

#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonParseError>
#include <QStringDecoder>

#include <charconv>
#include <cmath>

namespace jsonutil {

namespace {

bool parseArrayOrObject(const QByteArray &text, QJsonValue *out, QJsonParseError *error)
{
    const QJsonDocument doc = QJsonDocument::fromJson(text, error);
    if (error->error != QJsonParseError::NoError)
        return false;
    *out = doc.isArray() ? QJsonValue(doc.array()) : QJsonValue(doc.object());
    return true;
}

QString pythonFloat(double d)
{
    if (std::isnan(d))
        return QStringLiteral("nan");
    if (std::isinf(d))
        return d > 0 ? QStringLiteral("inf") : QStringLiteral("-inf");
    char buffer[64];
    const auto end = std::to_chars(buffer, buffer + sizeof(buffer), d).ptr;
    QString out = QString::fromLatin1(buffer, end - buffer);
    if (!out.contains(QLatin1Char('.')) && !out.contains(QLatin1Char('e')))
        out += QLatin1String(".0");
    return out;
}

void appendEscaped(QByteArray &out, const QString &s)
{
    out += '"';
    const QByteArray utf8 = s.toUtf8();
    for (char c : utf8) {
        switch (c) {
        case '"':
            out += "\\\"";
            break;
        case '\\':
            out += "\\\\";
            break;
        case '\n':
            out += "\\n";
            break;
        case '\r':
            out += "\\r";
            break;
        case '\t':
            out += "\\t";
            break;
        case '\b':
            out += "\\b";
            break;
        case '\f':
            out += "\\f";
            break;
        default:
            if (static_cast<unsigned char>(c) < 0x20) {
                char hex[8];
                snprintf(hex, sizeof(hex), "\\u%04x", static_cast<unsigned>(static_cast<unsigned char>(c)));
                out += hex;
            } else {
                out += c;
            }
        }
    }
    out += '"';
}

void write(QByteArray &out, const QJsonValue &value, int depth)
{
    const QByteArray pad(depth * 2 + 2, ' ');
    const QByteArray closePad(depth * 2, ' ');
    switch (value.type()) {
    case QJsonValue::Null:
    case QJsonValue::Undefined:
        out += "null";
        break;
    case QJsonValue::Bool:
        out += value.toBool() ? "true" : "false";
        break;
    case QJsonValue::Double: {
        const double d = value.toDouble();
        const qint64 i = value.toInteger(std::numeric_limits<qint64>::min());
        if (i != std::numeric_limits<qint64>::min())
            out += QByteArray::number(i);
        else if (std::floor(d) == d && std::abs(d) < 1e15)
            out += QByteArray::number(static_cast<qint64>(d));
        else
            out += pythonFloat(d).toLatin1();
        break;
    }
    case QJsonValue::String:
        appendEscaped(out, value.toString());
        break;
    case QJsonValue::Array: {
        const QJsonArray array = value.toArray();
        if (array.isEmpty()) {
            out += "[]";
            break;
        }
        out += "[\n";
        for (qsizetype i = 0; i < array.size(); ++i) {
            out += pad;
            write(out, array[i], depth + 1);
            if (i + 1 < array.size())
                out += ',';
            out += '\n';
        }
        out += closePad;
        out += ']';
        break;
    }
    case QJsonValue::Object: {
        const QJsonObject object = value.toObject();
        if (object.isEmpty()) {
            out += "{}";
            break;
        }
        out += "{\n";
        qsizetype left = object.size();
        for (auto it = object.begin(); it != object.end(); ++it) {
            out += pad;
            appendEscaped(out, it.key());
            out += ": ";
            write(out, it.value(), depth + 1);
            if (--left > 0)
                out += ',';
            out += '\n';
        }
        out += closePad;
        out += '}';
        break;
    }
    }
}

}  // namespace

bool isValidUtf8(const QByteArray &text)
{
    QStringDecoder decoder(QStringDecoder::Utf8, QStringDecoder::Flag::Stateless);
    (void)QString(decoder(text));
    return !decoder.hasError();
}

bool parse(const QByteArray &text, QJsonValue *out)
{
    qsizetype first = 0;
    while (first < text.size() && (text[first] == ' ' || text[first] == '\t' || text[first] == '\n' || text[first] == '\r'))
        ++first;
    QJsonParseError error{};
    if (first < text.size() && (text[first] == '{' || text[first] == '['))
        return parseArrayOrObject(text, out, &error);
    // A bare value: valid JSON, but QJsonDocument only takes arrays and objects.
    QJsonValue wrapped;
    if (!parseArrayOrObject('[' + text + ']', &wrapped, &error))
        return false;
    const QJsonArray array = wrapped.toArray();
    if (array.size() != 1)
        return false;
    *out = array[0];
    return true;
}

bool truthy(const QJsonValue &value)
{
    switch (value.type()) {
    case QJsonValue::Bool:
        return value.toBool();
    case QJsonValue::Double:
        return value.toDouble() != 0.0;
    case QJsonValue::String:
        return !value.toString().isEmpty();
    case QJsonValue::Array:
        return !value.toArray().isEmpty();
    case QJsonValue::Object:
        return !value.toObject().isEmpty();
    default:
        return false;
    }
}

QString str(const QJsonValue &value)
{
    switch (value.type()) {
    case QJsonValue::Null:
    case QJsonValue::Undefined:
        return QStringLiteral("None");
    case QJsonValue::Bool:
        return value.toBool() ? QStringLiteral("True") : QStringLiteral("False");
    case QJsonValue::Double: {
        const double d = value.toDouble();
        if (std::floor(d) == d && std::abs(d) < 9e15)
            return QString::number(static_cast<qint64>(d));
        return pythonFloat(d);
    }
    case QJsonValue::String:
        return value.toString();
    case QJsonValue::Array:
        return QString::fromUtf8(QJsonDocument(value.toArray()).toJson(QJsonDocument::Compact));
    case QJsonValue::Object:
        return QString::fromUtf8(QJsonDocument(value.toObject()).toJson(QJsonDocument::Compact));
    }
    return {};
}

QString strOr(const QJsonValue &value, const QString &fallback)
{
    return truthy(value) ? str(value) : fallback;
}

std::optional<qint64> toInt(const QJsonValue &value)
{
    switch (value.type()) {
    case QJsonValue::Bool:
        return value.toBool() ? 1 : 0;
    case QJsonValue::Double: {
        const double d = value.toDouble();
        if (std::isnan(d) || std::isinf(d))
            return std::nullopt;
        return static_cast<qint64>(d);  // truncates, like int(1.9)
    }
    case QJsonValue::String: {
        QString text = value.toString().trimmed();
        text.remove(QLatin1Char('_'));
        bool ok = false;
        const qint64 n = text.toLongLong(&ok);
        return ok ? std::optional<qint64>(n) : std::nullopt;
    }
    default:
        return std::nullopt;
    }
}

QByteArray dumps(const QJsonValue &value)
{
    QByteArray out;
    write(out, value, 0);
    out += '\n';
    return out;
}

}  // namespace jsonutil
